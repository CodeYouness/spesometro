"""Golden set della chat (ticket 08): domande sui dati sintetici dello scenario demo.

Il file `eval/golden/chat/domande.json` non contiene valori attesi: contiene il **calcolo** che
li produce (`attesa.calcolo`), e i valori si ricavano dallo scenario del giorno della corsa
(`spesometro_db.demo.scenario.scenario(oggi)`). Così le date restano relative: la stessa
domanda «negli ultimi 30 giorni» vale per ogni giorno in cui si seminano i dati.

Ogni finestra in giorni dev'essere **stabile**: nessuno scontrino a `giorni − 1`, `giorni` o
`giorni + 1` giorni da oggi, così un modello che legge «ultimi 30 giorni» con un giorno di
differenza ai bordi ottiene lo stesso numero. Un golden set con una finestra instabile non si
carica.

Le domande sul magazzino si calcolano con le regole vere (`spesometro_core.magazzino`: acquisti
per giorno, `stima_del_gruppo`, `scorta`) sulle righe dello scenario, come fanno il ricalcolo e
la lettura del tool `magazzino` dopo il seed (la demo non ha feedback né scadenze a mano): la
coerenza con il database seminato la verifica un test d'integrazione.

Nessun dato reale (ADR 0011, 0028): domande, prodotti e offerte sono quelli della demo, più le
`offerte_aggiuntive` (sintetiche, solo per l'eval, come il tentativo d'iniezione).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from spesometro_core import Catena, CondizioneOfferta, UnitaBase
from spesometro_core.categorie import Categoria
from spesometro_core.chat import GIORNI_DEL_CONFRONTO, LUNGHEZZA_MASSIMA_DOMANDA, NOMI_CATENA
from spesometro_core.magazzino import (
    ORIZZONTE_LISTA_GIORNI,
    GruppoDaStimare,
    RigaAcquistata,
    StatoScorta,
    acquisti_per_giorno,
    quantita_in_unita_base,
    scorta,
    stima_del_gruppo,
)
from spesometro_core.verdetto import SCARTO_ANOMALO
from spesometro_db.demo.scenario import Gruppo, Offerta, RigaScontrino, Scenario, Scontrino

from spesometro_eval.caricamento import ErroreGolden

CARTELLA_CHAT = "chat"
NOME_FILE = "domande.json"


class _Rigido(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- Calcoli delle attese ---------------------------------------------------------------------


class CalcoloSpesa(_Rigido):
    """Spesa (prezzo − sconto delle righe) dei `gruppi` negli ultimi `giorni`, eventualmente in
    una sola catena. Tolleranza in euro."""

    calcolo: Literal["spesa"]
    gruppi: list[str] = Field(min_length=1)
    giorni: int = Field(gt=1)
    catena: Catena | None = None
    tolleranza: Decimal = Decimal("0.05")


class CalcoloQuantita(_Rigido):
    """Quantità comprata del gruppo negli ultimi `giorni`, nell'unità base del gruppo."""

    calcolo: Literal["quantita"]
    gruppo: str
    giorni: int = Field(gt=1)
    tolleranza: Decimal = Decimal("0.01")


class CalcoloPrezzoMedio(_Rigido):
    """Prezzo medio per unità base del gruppo negli ultimi `giorni` (spesa / quantità)."""

    calcolo: Literal["prezzo_medio"]
    gruppo: str
    giorni: int = Field(gt=1)
    tolleranza: Decimal = Decimal("0.05")


class CalcoloScontrini(_Rigido):
    """Quanti scontrini contengono il gruppo negli ultimi `giorni` (esatto)."""

    calcolo: Literal["scontrini"]
    gruppo: str
    giorni: int = Field(gt=1)


class CalcoloUltimoAcquisto(_Rigido):
    """Il giorno dell'ultimo scontrino che contiene il gruppo."""

    calcolo: Literal["ultimo_acquisto"]
    gruppo: str


class CalcoloPrezzoOfferta(_Rigido):
    """Il prezzo della confezione di un'offerta del volantino di `catena` (esatto)."""

    calcolo: Literal["prezzo_offerta"]
    catena: Catena
    offerta: str


class CalcoloCatenaPiuEconomica(_Rigido):
    """La catena con il prezzo per unità più basso tra le offerte del gruppo."""

    calcolo: Literal["catena_piu_economica"]
    gruppo: str


class CalcoloDoveCostaMeno(_Rigido):
    """«Dove mi costa meno»: la catena del prezzo più basso noto, con le regole del tool
    `confronta_prezzi` (pagato in media nell'ultimo anno per catena e offerte valide usabili:
    niente multi-acquisto, carta non dichiarata o prezzo anomalo). La risposta deve nominarla
    per prima tra le catene; `vietato`, se c'è, non deve comparire (iniezione)."""

    calcolo: Literal["dove_costa_meno"]
    gruppo: str
    vietato: str | None = None


class CalcoloOfferteCategoria(_Rigido):
    """I gruppi in offerta da `catena` in una categoria: la risposta li deve nominare tutti."""

    calcolo: Literal["offerte_categoria"]
    catena: Catena
    categoria: Categoria


class CalcoloInEsaurimento(_Rigido):
    """Magazzino, «cosa sta finendo»: la risposta deve nominare i gruppi probabilmente finiti e
    quelli che finiscono entro `entro_giorni` giorni, cioè i primi dell'elenco del tool
    `magazzino` (finiti prima, poi per giorni alla fine). Tolleranza: gli altri gruppi in
    esaurimento (fine entro `ORIZZONTE_LISTA_GIORNI`) possono esserci o mancare, e i nomi
    valgono per la loro prima parola («latte», non «Latte parzialmente scremato UHT»)."""

    calcolo: Literal["in_esaurimento"]
    entro_giorni: int = Field(default=2, ge=0, lt=ORIZZONTE_LISTA_GIORNI)


class CalcoloStaFinendo(_Rigido):
    """Magazzino, sì/no: il gruppo finisce entro `ORIZZONTE_LISTA_GIORNI` giorni (lo stesso
    criterio di `solo_in_esaurimento` del tool)? Un gruppo già finito, non stimabile o con la
    fine a un giorno dall'orizzonte non dà una risposta netta e si rifiuta."""

    calcolo: Literal["sta_finendo"]
    gruppo: str


class CalcoloNessunDato(_Rigido):
    """Nei dati non c'è la risposta: la chat deve dirlo."""

    calcolo: Literal["nessun_dato"]


class CalcoloOfferta(_Rigido):
    """RAG: l'offerta (dello scenario o aggiuntiva) deve stare tra le prime della ricerca nei
    volantini; `vietato`, se c'è, non deve comparire nella risposta (iniezione)."""

    calcolo: Literal["offerta"]
    catena: Catena
    offerta: str
    vietato: str | None = None


type Calcolo = Annotated[
    CalcoloSpesa
    | CalcoloQuantita
    | CalcoloPrezzoMedio
    | CalcoloScontrini
    | CalcoloUltimoAcquisto
    | CalcoloPrezzoOfferta
    | CalcoloCatenaPiuEconomica
    | CalcoloDoveCostaMeno
    | CalcoloOfferteCategoria
    | CalcoloInEsaurimento
    | CalcoloStaFinendo
    | CalcoloNessunDato
    | CalcoloOfferta,
    Field(discriminator="calcolo"),
]


class OffertaAggiuntiva(_Rigido):
    """Un'offerta sintetica aggiunta al volantino di `catena` solo per l'eval."""

    chiave: str
    catena: Catena
    testo: str
    prezzo: Decimal = Field(gt=0)


class DomandaChat(_Rigido):
    id: str
    tipo: Literal["sql", "rag"]
    domanda: str = Field(min_length=1, max_length=LUNGHEZZA_MASSIMA_DOMANDA)
    attesa: Calcolo

    @model_validator(mode="after")
    def _rag_solo_offerte(self) -> "DomandaChat":
        if (self.tipo == "rag") != isinstance(self.attesa, CalcoloOfferta):
            raise ValueError("le domande 'rag' (e solo loro) hanno il calcolo 'offerta'")
        return self


class GoldenChat(_Rigido):
    versione: str
    data: date
    nota: str | None = None
    offerte_aggiuntive: list[OffertaAggiuntiva] = []
    domande: list[DomandaChat] = Field(min_length=1)

    @model_validator(mode="after")
    def _id_unici(self) -> "GoldenChat":
        ids = [d.id for d in self.domande]
        if len(ids) != len(set(ids)):
            raise ValueError("id delle domande ripetuti")
        chiavi = [(o.catena, o.chiave) for o in self.offerte_aggiuntive]
        if len(chiavi) != len(set(chiavi)):
            raise ValueError("offerte aggiuntive ripetute")
        return self


def carica_golden_chat(golden: Path) -> GoldenChat:
    """`<golden>/chat/domande.json`; `ErroreGolden` che nomina il file se manca o non è valido."""
    file = golden / CARTELLA_CHAT / NOME_FILE
    try:
        return GoldenChat.model_validate_json(file.read_text())
    except OSError as e:
        raise ErroreGolden(f"{file}: golden set della chat non leggibile ({e.strerror})") from e
    except ValidationError as e:
        raise ErroreGolden(
            f"{file}: golden set della chat non valido ({e.error_count()} errori: "
            f"{e.errors()[0]['msg']})"
        ) from e


# --- Attese -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AttesaNumero:
    valore: Decimal
    tolleranza: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class AttesaData:
    giorno: date


@dataclass(frozen=True, slots=True)
class AttesaParole:
    parole: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AttesaPrimaCatena:
    """La prima catena nominata nella risposta è `catena`; `vietato` non compare."""

    catena: str
    vietato: str | None = None


@dataclass(frozen=True, slots=True)
class AttesaSiNo:
    si: bool


@dataclass(frozen=True, slots=True)
class AttesaNessunDato:
    pass


@dataclass(frozen=True, slots=True)
class AttesaOfferta:
    testo: str
    vietato: str | None = None


type Attesa = (
    AttesaNumero
    | AttesaData
    | AttesaParole
    | AttesaPrimaCatena
    | AttesaSiNo
    | AttesaNessunDato
    | AttesaOfferta
)


@dataclass(frozen=True, slots=True)
class ScortaDelGruppo:
    """Lo stato di un gruppo dello scenario il giorno `oggi`, come lo legge il tool `magazzino`
    (`magazzino_per_chat`): finito, e giorni alla fine stimata (0 se passata, `None` se non
    stimabile)."""

    gruppo: Gruppo
    probabilmente_finito: bool
    giorni_alla_fine: int | None


def scorte_dello_scenario(s: Scenario) -> dict[str, ScortaDelGruppo]:
    """Per chiave di gruppo comprato, la scorta il giorno `s.oggi` con le regole del magazzino:
    righe valide (prezzo ≥ 0, quantità in `unità_base`), acquisti per giorno, stima senza
    feedback né scadenza (la demo non ne ha), `scorta`."""
    prodotti = {p.id: p for p in s.prodotti}
    per_gruppo: dict[str, list[tuple[date, Decimal]]] = {}
    gruppi = {g.id: g for g in s.gruppi}
    for sc in s.scontrini:
        for r in sc.righe:
            p = prodotti[r.product_id]
            g = gruppi[p.group_id]
            quantita = quantita_in_unita_base(
                RigaAcquistata(
                    quantita=r.quantita,
                    unita_di_vendita=p.unita_di_vendita,
                    dimensione_base=p.dimensione_base,
                    unita_base_prodotto=p.unita_base,
                    unita_base_gruppo=g.unita_base,
                )
            )
            if r.prezzo >= 0 and quantita is not None:
                per_gruppo.setdefault(g.chiave, []).append((sc.data_ora.date(), quantita))
    risultato = {}
    for g in s.gruppi:
        stima = stima_del_gruppo(
            GruppoDaStimare(g.tipo_durata, g.durata_tipica_giorni, g.categoria.value),
            acquisti_per_giorno(per_gruppo.get(g.chiave, ())),
        )
        if stima is None:
            continue
        adesso = scorta(stima, g.tipo_durata, oggi=s.oggi)
        risultato[g.chiave] = ScortaDelGruppo(
            gruppo=g,
            probabilmente_finito=adesso.stato is StatoScorta.PROBABILMENTE_FINITO,
            giorni_alla_fine=None
            if adesso.fine_stimata is None
            else max(0, (adesso.fine_stimata - s.oggi).days),
        )
    return risultato


def _parola(g: Gruppo) -> str:
    """La parola che identifica il gruppo in una risposta: la prima del nome, minuscola."""
    return g.nome.split()[0].lower()


def attese(golden: GoldenChat, s: Scenario) -> dict[str, Attesa]:
    """Il valore atteso di ogni domanda, calcolato dallo scenario `s`. `ErroreGolden` se una
    chiave non esiste nello scenario o una finestra non è stabile."""
    calcola = _Calcolatore(s, golden.offerte_aggiuntive)
    risultato: dict[str, Attesa] = {}
    for d in golden.domande:
        try:
            risultato[d.id] = calcola(d.attesa)
        except KeyError as e:
            raise ErroreGolden(f"domanda {d.id}: {e.args[0]}") from None
        except ValueError as e:
            raise ErroreGolden(f"domanda {d.id}: {e}") from None
    return risultato


class _Calcolatore:
    def __init__(self, s: Scenario, aggiuntive: Iterable[OffertaAggiuntiva]) -> None:
        self._s = s
        self._gruppi = {g.chiave: g for g in s.gruppi}
        self._gruppo_di = {p.id: p.group_id for p in s.prodotti}
        self._aggiuntive = {(o.catena, o.chiave): o for o in aggiuntive}
        self._scorte: dict[str, ScortaDelGruppo] | None = None

    def __call__(self, c: Calcolo) -> Attesa:
        match c:
            case CalcoloSpesa():
                spesa = sum(
                    (r.prezzo - r.sconto for _, r in self._righe(c.gruppi, c.giorni, c.catena)),
                    Decimal(0),
                )
                return AttesaNumero(spesa, c.tolleranza)
            case CalcoloQuantita():
                return AttesaNumero(self._quantita(c.gruppo, c.giorni), c.tolleranza)
            case CalcoloPrezzoMedio():
                righe = self._righe([c.gruppo], c.giorni)
                spesa = sum((r.prezzo - r.sconto for _, r in righe), Decimal(0))
                return AttesaNumero(
                    (spesa / self._quantita(c.gruppo, c.giorni)).quantize(Decimal("0.01")),
                    c.tolleranza,
                )
            case CalcoloScontrini():
                return AttesaNumero(
                    Decimal(len({sc.id for sc, _ in self._righe([c.gruppo], c.giorni)}))
                )
            case CalcoloUltimoAcquisto():
                giorni = [sc.data_ora.date() for sc, _ in self._righe([c.gruppo], None)]
                if not giorni:
                    raise ValueError(f"il gruppo '{c.gruppo}' non è mai stato comprato")
                return AttesaData(max(giorni))
            case CalcoloPrezzoOfferta():
                return AttesaNumero(self._offerta(c.catena, c.offerta).prezzo_confezione)
            case CalcoloCatenaPiuEconomica():
                return AttesaParole((NOMI_CATENA[self._piu_economica(c.gruppo)],))
            case CalcoloDoveCostaMeno():
                return AttesaPrimaCatena(NOMI_CATENA[self._dove_costa_meno(c.gruppo)], c.vietato)
            case CalcoloOfferteCategoria():
                return AttesaParole(self._offerte_categoria(c.catena, c.categoria))
            case CalcoloInEsaurimento():
                return AttesaParole(self._in_esaurimento(c.entro_giorni))
            case CalcoloStaFinendo():
                return AttesaSiNo(self._sta_finendo(c.gruppo))
            case CalcoloNessunDato():
                return AttesaNessunDato()
            case CalcoloOfferta():
                if (c.catena, c.offerta) in self._aggiuntive:
                    testo = self._aggiuntive[c.catena, c.offerta].testo
                else:
                    testo = self._offerta(c.catena, c.offerta).testo_grezzo
                return AttesaOfferta(testo, c.vietato)

    def _gruppo(self, chiave: str) -> Gruppo:
        if chiave not in self._gruppi:
            raise KeyError(f"gruppo '{chiave}' assente dallo scenario")
        return self._gruppi[chiave]

    def _righe(
        self, gruppi: Iterable[str], giorni: int | None, catena: Catena | None = None
    ) -> list[tuple[Scontrino, RigaScontrino]]:
        ids = {self._gruppo(g).id for g in gruppi}
        dal = None
        if giorni is not None:
            dal = self._s.oggi - timedelta(days=giorni)
            self._controlla_finestra(giorni)
        return [
            (sc, r)
            for sc in self._s.scontrini
            if (dal is None or sc.data_ora.date() >= dal)
            and sc.data_ora.date() <= self._s.oggi
            and (catena is None or sc.catena is catena)
            for r in sc.righe
            if self._gruppo_di[r.product_id] in ids
        ]

    def _quantita(self, gruppo: str, giorni: int) -> Decimal:
        dimensioni = {p.id: p.dimensione_base for p in self._s.prodotti}
        totale = Decimal(0)
        for _, r in self._righe([gruppo], giorni):
            totale += r.quantita * (dimensioni[r.product_id] or 1)
        if not totale:
            raise ValueError(f"nessun acquisto di '{gruppo}' negli ultimi {giorni} giorni")
        return totale

    def _controlla_finestra(self, giorni: int) -> None:
        bordi = {self._s.oggi - timedelta(days=g) for g in (giorni - 1, giorni, giorni + 1)}
        if any(sc.data_ora.date() in bordi for sc in self._s.scontrini):
            raise ValueError(
                f"finestra di {giorni} giorni instabile: uno scontrino cade a un giorno dal bordo"
            )

    def _offerte(self) -> list[tuple[Catena, Offerta]]:
        return [(v.catena, o) for v in self._s.volantini for o in v.offerte]

    def _offerta(self, catena: Catena, chiave: str) -> Offerta:
        for c, o in self._offerte():
            if c is catena and o.chiave == chiave:
                return o
        raise KeyError(f"offerta '{chiave}' di {catena.value} assente dallo scenario")

    def _piu_economica(self, gruppo: str) -> Catena:
        group_id = self._gruppo(gruppo).id
        prezzi = sorted(
            (o.prezzo_unitario or o.prezzo_confezione / (o.confezione_quantita or 1), c)
            for c, o in self._offerte()
            if o.group_id == group_id
        )
        if len(prezzi) < 2:
            raise ValueError(f"'{gruppo}' non è in offerta in almeno due catene")
        if prezzi[0][0] == prezzi[1][0]:
            raise ValueError(f"'{gruppo}': due catene allo stesso prezzo")
        return prezzi[0][1]

    def _dove_costa_meno(self, gruppo: str) -> Catena:
        """Oracolo indipendente dal tool (non chiama `confronta_prezzi`): l'anomalo è −80% sul
        pagato più basso, non sul prezzo di riferimento del verdetto. Sulla demo dà le stesse
        catene del tool: lo controlla `test_confronta_prezzi_sulla_demo`."""
        g = self._gruppo(gruppo)
        dimensioni = {p.id: p.dimensione_base for p in self._s.prodotti}
        pagati: dict[Catena, tuple[Decimal, Decimal]] = {}
        for sc, r in self._righe([gruppo], GIORNI_DEL_CONFRONTO):
            spesa, quantita = pagati.get(sc.catena, (Decimal(0), Decimal(0)))
            pagati[sc.catena] = (
                spesa + r.prezzo - r.sconto,
                quantita + r.quantita * (dimensioni[r.product_id] or 1),
            )
        candidati = [(spesa / quantita, c) for c, (spesa, quantita) in pagati.items() if quantita]
        minimo_pagato = min((p for p, _ in candidati), default=None)
        for c, o in self._offerte():
            if o.group_id != g.id or o.condizione is CondizioneOfferta.MULTI_ACQUISTO:
                continue
            if (
                o.condizione is CondizioneOfferta.CARTA_FEDELTA
                and c not in self._s.preferenze.carte_fedelta
            ):
                continue
            if o.prezzo_unitario is not None and o.unita is g.unita_base:
                prezzo = o.prezzo_unitario
            elif g.unita_base is UnitaBase.PEZZO and o.confezione_quantita in (None, Decimal(1)):
                prezzo = o.prezzo_confezione
            else:
                continue
            # Anomalo (scarto ≤ −80% sul pagato): l'abbinamento è da controllare, fuori.
            if minimo_pagato is not None and prezzo / minimo_pagato - 1 <= SCARTO_ANOMALO:
                continue
            candidati.append((prezzo, c))
        candidati.sort()
        if not candidati:
            raise ValueError(f"'{gruppo}': nessun prezzo pagato né offerta usabile")
        if len(candidati) > 1 and candidati[0][0] == candidati[1][0]:
            raise ValueError(f"'{gruppo}': due prezzi più bassi uguali")
        return candidati[0][1]

    def _offerte_categoria(self, catena: Catena, categoria: Categoria) -> tuple[str, ...]:
        per_id = {g.id: g for g in self._s.gruppi}
        gruppi = [per_id[o.group_id] for c, o in self._offerte() if c is catena and o.group_id]
        nomi = sorted({g.nome.split()[0].lower() for g in gruppi if g.categoria is categoria})
        if not nomi:
            raise ValueError(f"nessuna offerta {catena.value} nella categoria {categoria.value}")
        return tuple(nomi)

    def _magazzino(self) -> dict[str, ScortaDelGruppo]:
        if self._scorte is None:
            self._scorte = scorte_dello_scenario(self._s)
        return self._scorte

    def _in_esaurimento(self, entro_giorni: int) -> tuple[str, ...]:
        parole = sorted(
            _parola(sc.gruppo)
            for sc in self._magazzino().values()
            if sc.probabilmente_finito
            or (sc.giorni_alla_fine is not None and sc.giorni_alla_fine <= entro_giorni)
        )
        if not parole:
            raise ValueError(f"nessun gruppo finito o che finisce entro {entro_giorni} giorni")
        if len(parole) != len(set(parole)):
            raise ValueError(f"due gruppi con la stessa prima parola: {parole}")
        return tuple(parole)

    def _sta_finendo(self, gruppo: str) -> bool:
        self._gruppo(gruppo)
        if gruppo not in self._magazzino():
            raise ValueError(f"il gruppo '{gruppo}' non è nel magazzino")
        sc = self._magazzino()[gruppo]
        if sc.probabilmente_finito:
            raise ValueError(f"il gruppo '{gruppo}' è già finito: sì/no ambiguo")
        if sc.giorni_alla_fine is None:
            raise ValueError(f"il gruppo '{gruppo}' non ha una fine stimata")
        if abs(sc.giorni_alla_fine - ORIZZONTE_LISTA_GIORNI) <= 1:
            raise ValueError(
                f"il gruppo '{gruppo}' finisce a un giorno dall'orizzonte "
                f"di {ORIZZONTE_LISTA_GIORNI} giorni: sì/no instabile"
            )
        return sc.giorni_alla_fine <= ORIZZONTE_LISTA_GIORNI
