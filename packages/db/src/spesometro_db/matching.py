"""Matching delle righe di un `Receipt`: normalizza → decide → scrive (spec del matching).

Sta nel pacchetto del database perché l'eval (ticket 20) lo rigioca senza NiceGUI; il web esegue
solo il `Job`. `abbina_scontrino` restituisce l'esito riga per riga, che il `Job` riassume in
conteggi.

Passi per riga (spec, «Passi del matching»): (1) «non prodotto» per regola → `non_prodotto`
vero, salvo che l'utente abbia detto «è un prodotto» di una riga con quel testo
(`prodotto_forzato`) o che il testo abbia un alias esatto (`messi_da_parte`); (2) alias
esatto (stesso utente, catena e testo grezzo, non rifiutato) → il suo prodotto,
senza modello; (3) i primi 10 candidati per somiglianza a trigrammi; (4) somiglianza ≥ soglia
alta → il primo candidato, senza modello; tra soglia bassa e alta il modello sceglie uno dei
candidati o propone un prodotto nuovo; (5) sotto la bassa il modello propone prodotto e gruppo,
creati `auto`, senza candidati. Righe di zona grigia e righe nuove vanno al modello nella stessa
chiamata per scontrino. Ogni abbinamento nuovo crea un `ProductAlias` `auto` e scrive
`product_id` sulla riga.

Compatibilità (`decisione_matching.candidati_ammessi`, `decisione_compatibile`): una riga va a
un prodotto già in catalogo solo se compatibile per peso e `unità_base`; per somiglianza senza
modello serve anche lo stesso formato, se la riga ne stampa uno. L'alias esatto incompatibile
per peso lascia la riga da abbinare.

Righe identiche (stessa catena e stesso testo grezzo) si decidono una volta sola e portano allo
stesso `Product`. Per il gruppo di un prodotto nuovo il modello riceve tutti i gruppi
dell'utente e sceglie uno di essi o un gruppo nuovo; il formato non è un criterio, la sola regola
è la `unità_base` (ADR 0014 punto 9, ADR 0021 punto 7). I gruppi nuovi con la stessa chiave
(`chiave_gruppo_nuovo`) nello stesso scontrino sono un gruppo solo.

Tre fasi: lettura delle righe da abbinare; chiamata al modello fuori da ogni transazione (può
durare minuti); scrittura in una transazione che blocca il `Receipt` e scrive solo sulle righe
ancora da abbinare, dopo aver riletto alias e rifiuti dei testi: una decisione che la revisione
ha superato mentre il modello rispondeva non si applica (`decisione_ancora_valida`) e la riga
resta da abbinare. Rieseguire è sicuro: righe già abbinate o «non prodotto» non si toccano e,
se non resta nulla da decidere, il modello non si chiama. Gli errori del servizio del modello
(rete, 429 dopo il backoff dell'SDK) salgono a chi chiama senza aver scritto nulla.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from spesometro_core import Catena, UnitaBase, UnitaDiVendita
from spesometro_core.decisione_matching import (
    CandidatiAmmessi,
    Candidato,
    DecisionePasso,
    FormatoProdotto,
    FormatoRiga,
    Passo,
    candidati_ammessi,
    chiave_gruppo_nuovo,
    compatibile,
    compatibile_per_peso,
    confidenza_alias,
    decidi_passo,
    formato_della_riga,
)
from spesometro_core.matching_modello import (
    RIGHE_PER_BLOCCO,
    CandidatoProdotto,
    DimensioneBase,
    EsitoRiga,
    GruppoNuovo,
    MotivoRigaNonValida,
    ProdottoNuovo,
    RigaDaDecidere,
    RigaNonValida,
    SceltaCandidato,
    decidi_righe,
)
from spesometro_core.normalizzazione import RigaNormalizzata, normalizza_riga
from spesometro_core.provider.base import Provider
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.catalogo import (
    AliasEsatto,
    RigaDaAbbinare,
    ScontrinoDaAbbinare,
    abbina_righe,
    alias_esatti,
    blocca_righe_da_abbinare,
    candidati_simili,
    crea_alias,
    crea_gruppo,
    crea_prodotto,
    formati_dei_prodotti,
    gruppi_dell_utente,
    prodotti_candidati,
    prodotti_rifiutati,
    scontrino_da_abbinare,
    segna_non_prodotto,
    valori_alias,
    valori_gruppo,
    valori_prodotto,
)
from spesometro_db.guardrail import ControlloSpesa
from spesometro_db.volantini import accoda_riprova_offerte


@dataclass(frozen=True, slots=True)
class EsitoRigaMatching:
    """Com'è finita una riga che era da abbinare.

    `passo` `None`: la riga resta da abbinare e `motivo` dice perché. `product_id`, `group_id` e
    `confidenza` valgono per una riga abbinata. `candidati`: i primi 10 a trigrammi, in ordine di
    somiglianza, anche se la riga non è stata abbinata per somiglianza (servono all'eval per la
    curva precision–soglia e per la soglia bassa); vuoti per le righe risolte prima dei
    trigrammi («non prodotto», alias esatto).
    """

    receipt_line_id: uuid.UUID
    passo: Passo | None
    product_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    confidenza: Decimal | None = None
    motivo: MotivoRigaNonValida | None = None
    candidati: tuple[Candidato, ...] = ()

    @property
    def miglior_candidato(self) -> uuid.UUID | None:
        return self.candidati[0].product_id if self.candidati else None

    @property
    def somiglianza(self) -> Decimal | None:
        """La somiglianza del miglior candidato."""
        return self.candidati[0].somiglianza if self.candidati else None


@dataclass(frozen=True, slots=True)
class EsitoMatching:
    receipt_id: uuid.UUID
    righe: tuple[EsitoRigaMatching, ...]
    """Una per riga che era da abbinare e che questa esecuzione ha trattato, in ordine di testo
    grezzo."""
    modello: str
    versione_prompt: str
    costo_usd: Decimal
    """Somma dei blocchi; zero se il modello non è stato chiamato."""
    tempo_s: float
    """Tempo della chiamata al modello (tutti i blocchi)."""


def prodotto_della_riga(
    prodotto: ProdottoNuovo, riga: RigaNormalizzata
) -> ProdottoNuovo | RigaNonValida:
    """Il prodotto nuovo proposto dal modello, corretto da ciò che la riga dice da sé.

    Una quantità con decimali è in kg (Q19): il prodotto è `peso_variabile`, al kg, senza
    dimensione, qualunque cosa abbia proposto il modello. Se il modello l'ha messo in un gruppo
    esistente non al kg, la riga non è valida (ADR 0014 punto 9), e il peso è certo:
    `dimensione_stimata` falsa. Con quantità intera la proposta del modello resta com'è: un
    formato stampato ne fa una confezione, altrimenti un «peso variabile» del modello nasce
    stimato (`matching_modello`).
    """
    if riga.unita_di_vendita is not UnitaDiVendita.PESO_VARIABILE:
        return prodotto
    if not isinstance(prodotto.gruppo, GruppoNuovo) and prodotto.unita_base is not UnitaBase.KG:
        return RigaNonValida(MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO)
    return replace(
        prodotto,
        unita_di_vendita=UnitaDiVendita.PESO_VARIABILE,
        unita_base=UnitaBase.KG,
        dimensione=None,
        dimensione_stimata=False,
    )


type Decisione = AliasEsatto | DecisionePasso | EsitoRiga


def decisione_compatibile(
    decisa: Decisione, riga: FormatoRiga, formati: Mapping[uuid.UUID, FormatoProdotto]
) -> Decisione:
    """La decisione verso un prodotto già in catalogo, se il prodotto (`formati`, riletto nella
    transazione di scrittura) è compatibile con la riga; altrimenti la riga resta da abbinare
    con `PRODOTTO_INCOMPATIBILE`. Per l'alias esatto conta solo il peso (riga a peso e prodotto
    a confezione, o il contrario); per somiglianza e scelta del modello anche l'`unità_base`."""
    match decisa:
        case AliasEsatto(product_id=product_id):
            regola = compatibile_per_peso
        case (
            DecisionePasso(product_id=uuid.UUID() as product_id)
            | SceltaCandidato(prodotto_id=product_id)
        ):
            regola = compatibile
        case _:
            return decisa
    formato = formati.get(product_id)
    if formato is None or not regola(riga, formato):
        return RigaNonValida(MotivoRigaNonValida.PRODOTTO_INCOMPATIBILE)
    return decisa


def decisione_ancora_valida(
    decisa: Decisione, *, alias_ora: AliasEsatto | None, rifiutati: Collection[uuid.UUID]
) -> Decisione:
    """La decisione presa prima della chiamata al modello, se vale ancora al momento di scrivere.

    `alias_ora` è l'alias non rifiutato del testo e `rifiutati` i prodotti rifiutati per quel
    testo, riletti nella transazione di scrittura. Un abbinamento per alias vale se l'alias c'è
    ancora verso lo stesso prodotto (con lo stato e la confidenza di adesso: può essere stato
    confermato). Ogni altra decisione vale se intanto non è nato un alias verso un altro
    prodotto. Nessuna vale verso un prodotto ora rifiutato per quel testo. Altrimenti la riga
    resta da abbinare: `RigaNonValida` con `DECISIONE_SUPERATA`.
    """
    superata = RigaNonValida(MotivoRigaNonValida.DECISIONE_SUPERATA)
    match decisa:
        case AliasEsatto(product_id=product_id):
            if alias_ora is None or alias_ora.product_id != product_id:
                return superata
            return superata if product_id in rifiutati else alias_ora
        case DecisionePasso(product_id=product_id) | SceltaCandidato(prodotto_id=product_id):
            pass
        case ProdottoNuovo():
            product_id = None
        case RigaNonValida():
            return decisa
    if alias_ora is not None and alias_ora.product_id != product_id:
        return superata
    return superata if product_id in rifiutati else decisa


@dataclass(frozen=True, slots=True)
class _TestoDaDecidere:
    """Le righe con lo stesso testo grezzo: una decisione sola per tutte."""

    testo_grezzo: str
    righe: tuple[RigaDaAbbinare, ...]
    normalizzata: RigaNormalizzata
    alias: AliasEsatto | None = None
    """L'alias esatto del testo nella catena, se c'è: niente trigrammi, niente modello."""
    candidati: tuple[Candidato, ...] = ()
    """I primi 10 a trigrammi, se non c'è l'alias."""
    ammessi: CandidatiAmmessi = CandidatiAmmessi((), frozenset())
    """I candidati compatibili con la riga, e quelli che si abbinano senza modello."""

    @property
    def formato(self) -> FormatoRiga:
        return formato_della_riga(self.normalizzata)

    @property
    def passo(self) -> DecisionePasso:
        """Dove va il testo dopo i trigrammi (funzione del dominio, soglie comprese): decidono
        solo i candidati compatibili con la riga."""
        return decidi_passo(self.ammessi.compatibili, automatici=self.ammessi.automatici)


async def abbina_scontrino(
    session_factory: async_sessionmaker[AsyncSession],
    provider: Provider,
    *,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
    righe_per_blocco: int = RIGHE_PER_BLOCCO,
    controllo: ControlloSpesa | None = None,
) -> EsitoMatching | None:
    """Abbina le righe ancora da abbinare del `Receipt` `receipt_id` dell'utente `user_id`.

    `None` se il `Receipt` non è dell'utente (o non esiste): nulla viene letto né scritto.
    `provider` è il modello di testo (`TEXT_PROVIDER`), chiamato senza immagini con le sole
    righe: mai data, ora o totale. Un blocco con output non valido, rifiuto o risposta troncata
    si richiede diviso in due, poi lascia da abbinare le sue righe; gli altri proseguono.
    `controllo`: i tetti di spesa per la riprova delle offerte che un gruppo nuovo accoda. `None`
    significa nessun controllo, solo per eval e strumenti: l'app lo passa sempre.
    """
    async with session_factory() as session:
        scontrino = await scontrino_da_abbinare(session, user_id=user_id, receipt_id=receipt_id)
        if scontrino is None:
            return None
        normalizzate = {
            r.id: normalizza_riga(r.testo_grezzo, scontrino.catena, r.quantita)
            for r in scontrino.righe
        }
        alias = await alias_esatti(
            session,
            user_id=user_id,
            catena=scontrino.catena,
            testi={r.testo_grezzo for r in scontrino.righe},
        )
        da_parte = messi_da_parte(scontrino.righe, normalizzate, con_alias=alias.keys())
        non_prodotti = [r.id for r in scontrino.righe if r.testo_grezzo in da_parte]
        testi = _per_testo(scontrino, normalizzate, da_parte=da_parte)
        testi = await _con_alias_e_candidati(session, user_id, scontrino.catena, testi, alias)
        formati = await formati_dei_prodotti(
            session, user_id=user_id, prodotti={c.product_id for t in testi for c in t.candidati}
        )
        testi = [
            replace(t, ammessi=candidati_ammessi(t.candidati, t.formato, formati)) for t in testi
        ]
        # Nome, marca, formato e gruppo dei candidati: per il modello e per l'esito.
        dettagli = await prodotti_candidati(
            session,
            user_id=user_id,
            prodotti={c.product_id for t in testi for c in t.candidati},
        )
        gruppi_candidati = await gruppi_dell_utente(session, user_id=user_id)
    al_modello = [t for t in testi if t.alias is None and not _per_somiglianza(t)]
    decisione = await decidi_righe(
        provider,
        [_riga_da_decidere(t, scontrino, dettagli) for t in al_modello],
        gruppi=gruppi_candidati,
        righe_per_blocco=righe_per_blocco,
    )
    dal_modello = {
        t.testo_grezzo: esito for t, esito in zip(al_modello, decisione.decisioni, strict=True)
    }
    async with session_factory() as session, session.begin():
        ancora = await blocca_righe_da_abbinare(session, user_id=user_id, receipt_id=receipt_id)
        esiti: dict[uuid.UUID, EsitoRigaMatching] = {}
        non_prodotti = [riga for riga in non_prodotti if riga in ancora]
        await segna_non_prodotto(session, user_id=user_id, righe=non_prodotti)
        for riga in non_prodotti:
            esiti[riga] = EsitoRigaMatching(riga, Passo.NON_PRODOTTO)
        gruppi = {p: d.gruppo_id for p, d in dettagli.items()}
        scrittura = _Scrittura(session, user_id=user_id, scontrino=scontrino, gruppi=gruppi)
        # Riletti dopo il lock: mentre il modello rispondeva la revisione può aver rifiutato o
        # cambiato un alias, o rifiutato un prodotto per un testo.
        alias_ora = await alias_esatti(
            session, user_id=user_id, catena=scontrino.catena, testi=[t.testo_grezzo for t in testi]
        )
        rifiutati = await prodotti_rifiutati(
            session,
            user_id=user_id,
            catena=scontrino.catena,
            testi={t.testo_grezzo: t.normalizzata.testo for t in testi},
        )
        formati_ora = await formati_dei_prodotti(
            session,
            user_id=user_id,
            prodotti={a.product_id for a in alias_ora.values()}
            | {c.product_id for t in testi for c in t.candidati},
        )
        for testo in testi:
            righe = [r.id for r in testo.righe if r.id in ancora]
            if not righe:
                continue
            decisa = decisione_ancora_valida(
                testo.alias
                or (testo.passo if _per_somiglianza(testo) else dal_modello[testo.testo_grezzo]),
                alias_ora=alias_ora.get(testo.testo_grezzo),
                rifiutati=rifiutati.get(testo.testo_grezzo, frozenset()),
            )
            decisa = decisione_compatibile(decisa, testo.formato, formati_ora)
            for riga, esito in zip(
                righe, await scrittura.applica(testo, righe, decisa), strict=True
            ):
                esiti[riga] = replace(esito, candidati=testo.candidati)
        if scrittura.gruppi_creati:
            # Gruppi nuovi: le offerte ancora valide possono ora abbinarsi (ADR 0023).
            await accoda_riprova_offerte(session, user_id=user_id, controllo=controllo)
    return EsitoMatching(
        receipt_id=receipt_id,
        righe=tuple(esiti[r.id] for r in scontrino.righe if r.id in esiti),
        modello=decisione.modello,
        versione_prompt=decisione.versione_prompt,
        costo_usd=decisione.costo_usd,
        tempo_s=decisione.tempo_s,
    )


def messi_da_parte(
    righe: Iterable[RigaDaAbbinare],
    normalizzate: Mapping[uuid.UUID, RigaNormalizzata],
    *,
    con_alias: Collection[str],
) -> frozenset[str]:
    """I testi grezzi delle `righe` che la regola mette da parte come «non prodotto» (passo 1).

    Un testo che la regola riconosce resta tra quelli da abbinare se ha un alias esatto non
    rifiutato (`con_alias`): l'alias vince sulla regola, così un «non prodotto» abbinato una
    volta non torna da parte negli scontrini dopo, nella stessa catena; i trigrammi non bastano.
    Resta anche se una delle sue righe è `prodotto_forzato`: le righe si decidono per testo e
    basta una riga forzata perché tutto il testo, nello scontrino, sia un prodotto (decisione
    semplice: due righe uguali dello stesso scontrino sono lo stesso articolo).
    """
    righe = list(righe)
    forzati = {r.testo_grezzo for r in righe if r.prodotto_forzato}
    return frozenset(
        r.testo_grezzo
        for r in righe
        if normalizzate[r.id].non_prodotto
        and r.testo_grezzo not in forzati
        and r.testo_grezzo not in con_alias
    )


async def _con_alias_e_candidati(
    session: AsyncSession,
    user_id: uuid.UUID,
    catena: Catena,
    testi: list[_TestoDaDecidere],
    alias: Mapping[str, AliasEsatto],
) -> list[_TestoDaDecidere]:
    """I testi con l'alias esatto (passo 2, `alias` dei testi dello scontrino) o, se non c'è, i
    candidati a trigrammi (passo 3)."""
    completi = []
    for testo in testi:
        if testo.testo_grezzo in alias:
            completi.append(replace(testo, alias=alias[testo.testo_grezzo]))
            continue
        candidati = await candidati_simili(
            session,
            user_id=user_id,
            catena=catena,
            testo_grezzo=testo.testo_grezzo,
            testo_normalizzato=testo.normalizzata.testo,
        )
        completi.append(replace(testo, candidati=candidati))
    return completi


def _per_somiglianza(testo: _TestoDaDecidere) -> bool:
    """Abbinato al primo candidato per somiglianza ≥ soglia alta (passo 4), senza modello."""
    return testo.alias is None and testo.passo.passo is Passo.TRIGRAMMI


def _per_testo(
    scontrino: ScontrinoDaAbbinare,
    normalizzate: dict[uuid.UUID, RigaNormalizzata],
    *,
    da_parte: Collection[str],
) -> list[_TestoDaDecidere]:
    """Le righe prodotto (testo non in `da_parte`) raggruppate per testo grezzo, nell'ordine
    della prima occorrenza.

    La normalizzazione del gruppo è quella di una riga a peso, se ce n'è una: una quantità con
    decimali dice che l'articolo è venduto al kg anche per le righe uguali a quantità intera.
    """
    gruppi: dict[str, list[RigaDaAbbinare]] = {}
    for riga in scontrino.righe:
        if riga.testo_grezzo not in da_parte:
            gruppi.setdefault(riga.testo_grezzo, []).append(riga)
    testi = []
    for testo, righe in gruppi.items():
        a_peso = [
            r for r in righe if normalizzate[r.id].unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
        ]
        rappresentante = (a_peso or righe)[0]
        testi.append(_TestoDaDecidere(testo, tuple(righe), normalizzate[rappresentante.id]))
    return testi


def candidati_per_il_modello(
    candidati: Sequence[Candidato],
    dettagli: Mapping[uuid.UUID, CandidatoProdotto],
    *,
    automatici: Collection[uuid.UUID] | None = None,
) -> tuple[CandidatoProdotto, ...]:
    """I candidati che il modello riceve per una riga, in ordine di somiglianza (spec, passo 4).

    `candidati` sono quelli compatibili con la riga (`candidati_ammessi`) e `automatici` quelli
    che si abbinano senza modello (`None`: tutti). Solo in zona grigia (tra soglia bassa e alta,
    o sopra l'alta con un formato diverso): sotto la bassa il modello propone direttamente un
    prodotto nuovo, senza candidati; sopra l'alta il modello non si chiama. Un candidato senza
    dettagli (prodotto non dell'utente) non si manda.
    """
    if decidi_passo(candidati, automatici=automatici).passo is not Passo.MODELLO_CANDIDATI:
        return ()
    return tuple(dettagli[c.product_id] for c in candidati if c.product_id in dettagli)


def _riga_da_decidere(
    testo: _TestoDaDecidere,
    scontrino: ScontrinoDaAbbinare,
    dettagli: Mapping[uuid.UUID, CandidatoProdotto],
) -> RigaDaDecidere:
    dimensione = testo.normalizzata.dimensione
    return RigaDaDecidere(
        testo_grezzo=testo.testo_grezzo,
        testo_normalizzato=testo.normalizzata.testo,
        catena=scontrino.catena,
        dimensione=(
            None
            if dimensione is None
            else DimensioneBase(dimensione.quantita_base, dimensione.unita_base)
        ),
        candidati=candidati_per_il_modello(
            testo.ammessi.compatibili, dettagli, automatici=testo.ammessi.automatici
        ),
    )


class _Scrittura:
    """Scrive le decisioni di uno scontrino, nella transazione aperta da `abbina_scontrino`."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        scontrino: ScontrinoDaAbbinare,
        gruppi: dict[uuid.UUID, uuid.UUID | None],
    ) -> None:
        self._session = session
        self._user_id = user_id
        self._scontrino = scontrino
        # Prodotto → gruppo, dei prodotti già in catalogo che le decisioni nominano.
        self._gruppi = gruppi
        # Chiave del gruppo nuovo → id e `unita_base` del gruppo già creato in questo scontrino.
        self._gruppi_nuovi: dict[str, tuple[uuid.UUID, UnitaBase]] = {}

    async def applica(
        self,
        testo: _TestoDaDecidere,
        righe: Sequence[uuid.UUID],
        esito: AliasEsatto | DecisionePasso | EsitoRiga,
    ) -> list[EsitoRigaMatching]:
        """Un esito per ognuna delle `righe` (tutte con lo stesso testo grezzo)."""
        match esito:
            case AliasEsatto():
                return await self._alias(righe, esito)
            case DecisionePasso(passo=Passo.TRIGRAMMI, product_id=uuid.UUID() as product_id):
                assert esito.confidenza is not None  # garantito da `decidi_passo`
                return await self._abbina(
                    testo, righe, Passo.TRIGRAMMI, product_id, esito.confidenza
                )
            case DecisionePasso():
                raise ValueError(f"passo senza abbinamento: {esito.passo}")
            case RigaNonValida(motivo=motivo):
                return [EsitoRigaMatching(r, None, motivo=motivo) for r in righe]
            case SceltaCandidato(prodotto_id=product_id, confidenza=confidenza):
                # Il dominio ha già verificato che sia tra i candidati di questa riga.
                return await self._abbina(
                    testo, righe, Passo.MODELLO_CANDIDATI, product_id, confidenza
                )
            case ProdottoNuovo():
                return await self._prodotto_nuovo(testo, righe, esito)

    async def _alias(
        self, righe: Sequence[uuid.UUID], alias: AliasEsatto
    ) -> list[EsitoRigaMatching]:
        """Le righe al prodotto dell'alias: nessun alias nuovo, la confidenza è quella dell'alias
        (1 se `rivisto`)."""
        await abbina_righe(
            self._session, user_id=self._user_id, righe=righe, product_id=alias.product_id
        )
        confidenza = confidenza_alias(alias.stato, alias.confidenza)
        return [
            EsitoRigaMatching(
                r,
                Passo.ALIAS,
                product_id=alias.product_id,
                group_id=alias.group_id,
                confidenza=confidenza,
            )
            for r in righe
        ]

    async def _abbina(
        self,
        testo: _TestoDaDecidere,
        righe: Sequence[uuid.UUID],
        passo: Passo,
        product_id: uuid.UUID,
        confidenza: Decimal,
    ) -> list[EsitoRigaMatching]:
        """Le righe a un prodotto già in catalogo, con un `ProductAlias` `auto` (passo 5)."""
        await crea_alias(
            self._session,
            valori_alias(
                user_id=self._user_id,
                catena=self._scontrino.catena,
                testo_grezzo=testo.testo_grezzo,
                testo_normalizzato=testo.normalizzata.testo,
                product_id=product_id,
                receipt_id=self._scontrino.receipt_id,
                confidenza=confidenza,
            ),
        )
        await abbina_righe(self._session, user_id=self._user_id, righe=righe, product_id=product_id)
        group_id = self._gruppi.get(product_id)
        return [
            EsitoRigaMatching(
                r, passo, product_id=product_id, group_id=group_id, confidenza=confidenza
            )
            for r in righe
        ]

    async def _prodotto_nuovo(
        self, testo: _TestoDaDecidere, righe: Sequence[uuid.UUID], proposta: ProdottoNuovo
    ) -> list[EsitoRigaMatching]:
        prodotto = prodotto_della_riga(proposta, testo.normalizzata)
        if isinstance(prodotto, RigaNonValida):
            return [EsitoRigaMatching(r, None, motivo=prodotto.motivo) for r in righe]
        group_id = await self._gruppo(prodotto)
        if group_id is None:
            motivo = MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO
            return [EsitoRigaMatching(r, None, motivo=motivo) for r in righe]
        receipt_id = self._scontrino.receipt_id
        product_id = await crea_prodotto(
            self._session,
            valori_prodotto(
                prodotto,
                dimensione_letta=testo.normalizzata.dimensione,
                user_id=self._user_id,
                receipt_id=receipt_id,
                group_id=group_id,
            ),
        )
        await crea_alias(
            self._session,
            valori_alias(
                user_id=self._user_id,
                catena=self._scontrino.catena,
                testo_grezzo=testo.testo_grezzo,
                testo_normalizzato=testo.normalizzata.testo,
                product_id=product_id,
                receipt_id=receipt_id,
                confidenza=prodotto.confidenza,
            ),
        )
        await abbina_righe(self._session, user_id=self._user_id, righe=righe, product_id=product_id)
        return [
            EsitoRigaMatching(
                r,
                Passo.MODELLO_NUOVO,
                product_id=product_id,
                group_id=group_id,
                confidenza=prodotto.confidenza,
            )
            for r in righe
        ]

    async def _gruppo(self, prodotto: ProdottoNuovo) -> uuid.UUID | None:
        """L'id del gruppo del prodotto, creato se è nuovo e non ancora visto nello scontrino.

        `None` se il gruppo nuovo con la stessa chiave, già creato, ha un'altra `unita_base`:
        un prodotto sta in un gruppo solo se coincide (ADR 0014 punto 9).
        """
        if not isinstance(prodotto.gruppo, GruppoNuovo):
            return prodotto.gruppo
        chiave = chiave_gruppo_nuovo(prodotto.gruppo.nome)
        gia_creato = self._gruppi_nuovi.get(chiave)
        if gia_creato is not None:
            group_id, unita_base = gia_creato
            return group_id if unita_base is prodotto.unita_base else None
        group_id = await crea_gruppo(
            self._session,
            valori_gruppo(
                prodotto.gruppo,
                user_id=self._user_id,
                unita_base=prodotto.unita_base,
                formato_riferimento=prodotto.dimensione,
            ),
        )
        self._gruppi_nuovi[chiave] = (group_id, prodotto.unita_base)
        return group_id

    @property
    def gruppi_creati(self) -> int:
        return len(self._gruppi_nuovi)
