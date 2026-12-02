"""Matching delle righe di un `Receipt`: normalizza → decide → scrive (spec del matching).

Sta nel pacchetto del database perché l'eval (ticket 20) lo rigioca senza NiceGUI; il web esegue
solo il `Job`. `abbina_scontrino` restituisce l'esito riga per riga, che il `Job` riassume in
conteggi.

Passi per riga (spec, «Passi del matching»): (1) «non prodotto» per regola → `non_prodotto`
vero; (2) alias esatto (stesso utente, catena e testo grezzo, non rifiutato) → il suo prodotto,
senza modello; (3) candidati a trigrammi e (4) scelta del modello tra i candidati arrivano con i
ticket 10–12; (5) altrimenti il modello propone prodotto e gruppo, creati `auto`. Ogni
abbinamento nuovo crea un `ProductAlias` `auto` e scrive `product_id` sulla riga.

Righe identiche (stessa catena e stesso testo grezzo) si decidono una volta sola e portano allo
stesso `Product`. I gruppi nuovi con la stessa chiave (`chiave_gruppo_nuovo`) nello stesso
scontrino sono un gruppo solo.

Tre fasi: lettura delle righe da abbinare; chiamata al modello fuori da ogni transazione (può
durare minuti); scrittura in una transazione che blocca il `Receipt` e scrive solo sulle righe
ancora da abbinare. Rieseguire è sicuro: righe già abbinate o «non prodotto» non si toccano e,
se non resta nulla da decidere, il modello non si chiama. Gli errori del servizio del modello
(rete, 429 dopo il backoff dell'SDK) salgono a chi chiama senza aver scritto nulla.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from spesometro_core import UnitaBase, UnitaDiVendita
from spesometro_core.decisione_matching import Passo, chiave_gruppo_nuovo, confidenza_alias
from spesometro_core.matching_modello import (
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
    crea_alias,
    crea_gruppo,
    crea_prodotto,
    scontrino_da_abbinare,
    segna_non_prodotto,
    valori_alias,
    valori_gruppo,
    valori_prodotto,
)


@dataclass(frozen=True, slots=True)
class EsitoRigaMatching:
    """Com'è finita una riga che era da abbinare.

    `passo` `None`: la riga resta da abbinare e `motivo` dice perché. `product_id`, `group_id` e
    `confidenza` valgono per una riga abbinata. `miglior_candidato` e `somiglianza`: il primo
    candidato a trigrammi, quando ci saranno (ticket 10).
    """

    receipt_line_id: uuid.UUID
    passo: Passo | None
    product_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    confidenza: Decimal | None = None
    motivo: MotivoRigaNonValida | None = None
    miglior_candidato: uuid.UUID | None = None
    somiglianza: Decimal | None = None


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
    esistente non al kg, la riga non è valida (ADR 0014 punto 9). Con quantità intera la
    proposta del modello resta com'è.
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


@dataclass(frozen=True, slots=True)
class _TestoDaDecidere:
    """Le righe con lo stesso testo grezzo: una decisione sola per tutte."""

    testo_grezzo: str
    righe: tuple[RigaDaAbbinare, ...]
    normalizzata: RigaNormalizzata
    alias: AliasEsatto | None = None
    """L'alias esatto del testo nella catena, se c'è: la riga non va al modello."""


async def abbina_scontrino(
    session_factory: async_sessionmaker[AsyncSession],
    provider: Provider,
    *,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
) -> EsitoMatching | None:
    """Abbina le righe ancora da abbinare del `Receipt` `receipt_id` dell'utente `user_id`.

    `None` se il `Receipt` non è dell'utente (o non esiste): nulla viene letto né scritto.
    `provider` è il modello di testo (`TEXT_PROVIDER`), chiamato senza immagini con le sole
    righe: mai data, ora o totale. Un blocco con output non valido, rifiuto o risposta troncata
    lascia da abbinare le sue righe; gli altri proseguono.
    """
    async with session_factory() as session:
        scontrino = await scontrino_da_abbinare(session, user_id=user_id, receipt_id=receipt_id)
        if scontrino is None:
            return None
        normalizzate = {
            r.id: normalizza_riga(r.testo_grezzo, scontrino.catena, r.quantita)
            for r in scontrino.righe
        }
        non_prodotti = [r.id for r in scontrino.righe if normalizzate[r.id].non_prodotto]
        testi = _per_testo(scontrino, normalizzate)
        alias = await alias_esatti(
            session,
            user_id=user_id,
            catena=scontrino.catena,
            testi=[t.testo_grezzo for t in testi],
        )
    testi = [replace(t, alias=alias.get(t.testo_grezzo)) for t in testi]
    al_modello = [t for t in testi if t.alias is None]
    # Ticket 12: i gruppi dell'utente come candidati. Qui ogni prodotto nuovo ha un gruppo nuovo.
    decisione = await decidi_righe(
        provider, [_riga_da_decidere(t, scontrino) for t in al_modello], gruppi=[]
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
        scrittura = _Scrittura(session, user_id=user_id, scontrino=scontrino)
        for testo in testi:
            righe = [r.id for r in testo.righe if r.id in ancora]
            if righe:
                decisa = testo.alias or dal_modello[testo.testo_grezzo]
                for riga, esito in zip(
                    righe, await scrittura.applica(testo, righe, decisa), strict=True
                ):
                    esiti[riga] = esito
    return EsitoMatching(
        receipt_id=receipt_id,
        righe=tuple(esiti[r.id] for r in scontrino.righe if r.id in esiti),
        modello=decisione.modello,
        versione_prompt=decisione.versione_prompt,
        costo_usd=decisione.costo_usd,
        tempo_s=decisione.tempo_s,
    )


def _per_testo(
    scontrino: ScontrinoDaAbbinare, normalizzate: dict[uuid.UUID, RigaNormalizzata]
) -> list[_TestoDaDecidere]:
    """Le righe prodotto raggruppate per testo grezzo, nell'ordine della prima occorrenza.

    La normalizzazione del gruppo è quella di una riga a peso, se ce n'è una: una quantità con
    decimali dice che l'articolo è venduto al kg anche per le righe uguali a quantità intera.
    """
    gruppi: dict[str, list[RigaDaAbbinare]] = {}
    for riga in scontrino.righe:
        if not normalizzate[riga.id].non_prodotto:
            gruppi.setdefault(riga.testo_grezzo, []).append(riga)
    testi = []
    for testo, righe in gruppi.items():
        a_peso = [
            r for r in righe if normalizzate[r.id].unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
        ]
        rappresentante = (a_peso or righe)[0]
        testi.append(_TestoDaDecidere(testo, tuple(righe), normalizzate[rappresentante.id]))
    return testi


def _riga_da_decidere(testo: _TestoDaDecidere, scontrino: ScontrinoDaAbbinare) -> RigaDaDecidere:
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
    )


class _Scrittura:
    """Scrive le decisioni di uno scontrino, nella transazione aperta da `abbina_scontrino`."""

    def __init__(
        self, session: AsyncSession, *, user_id: uuid.UUID, scontrino: ScontrinoDaAbbinare
    ) -> None:
        self._session = session
        self._user_id = user_id
        self._scontrino = scontrino
        # Chiave del gruppo nuovo → id e `unita_base` del gruppo già creato in questo scontrino.
        self._gruppi_nuovi: dict[str, tuple[uuid.UUID, UnitaBase]] = {}

    async def applica(
        self,
        testo: _TestoDaDecidere,
        righe: Sequence[uuid.UUID],
        esito: AliasEsatto | EsitoRiga,
    ) -> list[EsitoRigaMatching]:
        """Un esito per ognuna delle `righe` (tutte con lo stesso testo grezzo)."""
        match esito:
            case AliasEsatto():
                return await self._alias(righe, esito)
            case RigaNonValida(motivo=motivo):
                return [EsitoRigaMatching(r, None, motivo=motivo) for r in righe]
            case SceltaCandidato():
                # Senza candidati (ticket 10–11) il dominio non può sceglierne uno.
                raise NotImplementedError("scelta tra candidati: ticket 11")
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
