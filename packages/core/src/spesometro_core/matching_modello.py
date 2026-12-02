"""Chiamata al modello di testo del matching (SPEC §3.3; spec del matching; ADR 0012, 0014, 0021).

Dato un elenco di righe da decidere, con i loro candidati, e tutti i gruppi dell'utente, il
modello sceglie per ogni riga un candidato oppure propone un prodotto nuovo col suo gruppo. Le
righe vanno al `Provider` a blocchi di `RIGHE_PER_BLOCCO`, una chiamata per blocco, in sequenza e
senza immagini. Ogni riga della risposta si valida da sola: una riga non valida non fa perdere le
altre. Nessun database: il `Provider` arriva da fuori, come in `estrazione_scontrino`.
"""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.enumerazioni import Attributo, Catena, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.errori_estrazione import Violazione, violazioni_di
from spesometro_core.provider.base import Provider, RispostaProvider
from spesometro_core.provider.listino import costo_usd
from spesometro_core.redazione import Json

VERSIONE_PROMPT_MATCHING = "matching-v1"
RIGHE_PER_BLOCCO = 15

PROMPT_MATCHING = """\
Abbina righe di scontrini di supermercati italiani a prodotti di un catalogo.
"""


@dataclass(frozen=True)
class DimensioneBase:
    """Dimensione di una confezione già convertita in `unita_base`."""

    quantita: Decimal
    unita_base: UnitaBase


@dataclass(frozen=True)
class CandidatoProdotto:
    id: UUID
    nome: str
    marca: str | None
    dimensione: DimensioneBase | None  # il formato del prodotto
    gruppo_id: UUID | None


@dataclass(frozen=True)
class GruppoCandidato:
    id: UUID
    nome: str
    categoria: Categoria | None
    unita_base: UnitaBase


@dataclass(frozen=True)
class RigaDaDecidere:
    """Ciò che il modello riceve di una riga: mai data, ora, totale o altro dello scontrino."""

    testo_grezzo: str
    testo_normalizzato: str
    catena: Catena
    dimensione: DimensioneBase | None  # letta dalla regex, se stampata
    candidati: tuple[CandidatoProdotto, ...] = ()


@dataclass(frozen=True)
class SceltaCandidato:
    prodotto_id: UUID
    confidenza: Decimal


@dataclass(frozen=True)
class GruppoNuovo:
    """Gruppo proposto dal modello: eredita la durata tipica della categoria se è stimata."""

    nome: str
    categoria: Categoria
    tipo_durata: TipoDurata
    durata_tipica_giorni: int | None


@dataclass(frozen=True)
class ProdottoNuovo:
    nome: str
    marca: str | None
    unita_di_vendita: UnitaDiVendita
    dimensione: Decimal | None  # in `unita_base`; None per i prodotti a peso
    dimensione_stimata: bool  # vera se la dimensione la propone il modello, non la regex
    unita_base: UnitaBase
    categoria: Categoria
    attributi: frozenset[Attributo]
    gruppo: UUID | GruppoNuovo  # l'id di un gruppo candidato o il gruppo da creare
    confidenza: Decimal


class MotivoRigaNonValida(StrEnum):
    # Della singola riga: le altre righe del blocco proseguono.
    SCHEMA_VIOLATO = "schema_violato"  # campi mancanti, tipi sbagliati, scelta non univoca
    PRODOTTO_NON_CANDIDATO = "prodotto_non_candidato"
    GRUPPO_NON_CANDIDATO = "gruppo_non_candidato"
    CATEGORIA_FUORI_LISTA = "categoria_fuori_lista"
    ATTRIBUTO_FUORI_INSIEME = "attributo_fuori_insieme"
    UNITA_BASE_DIVERSA_DAL_GRUPPO = "unita_base_diversa_dal_gruppo"  # ADR 0014, punto 9
    # Prodotto a peso non al kg, o dimensione letta dalla regex in un'altra unità.
    UNITA_BASE_INCOERENTE = "unita_base_incoerente"
    CONFIDENZA_FUORI_INTERVALLO = "confidenza_fuori_intervallo"
    RIGA_MANCANTE = "riga_mancante"
    RIGA_RIPETUTA = "riga_ripetuta"


@dataclass(frozen=True)
class RigaNonValida:
    """Una riga che resta da abbinare. Nessun valore scritto dal modello: solo il motivo e, se
    viene dalla validazione dello schema, percorsi e codici delle violazioni."""

    motivo: MotivoRigaNonValida
    violazioni: tuple[Violazione, ...] = ()


EsitoRiga = SceltaCandidato | ProdottoNuovo | RigaNonValida


@dataclass(frozen=True)
class EsitoMatchingModello:
    decisioni: tuple[EsitoRiga, ...]  # una per riga, nell'ordine dell'ingresso
    modello: str
    versione_prompt: str
    costo_usd: Decimal  # somma di tutti i blocchi
    tempo_s: float  # orologio, dall'ingresso all'esito


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Schema della risposta. Tutti i campi sono obbligatori (anche quelli che possono essere `null`):
# lo chiede l'output strutturato in modalità strict. I limiti che i servizi non accettano restano
# validati da Pydantic, riga per riga.


class RispostaGruppoNuovo(_Schema):
    nome: Annotated[str, Field(min_length=1)]
    tipo_durata: TipoDurata


class RispostaProdottoNuovo(_Schema):
    nome: Annotated[str, Field(min_length=1)]
    marca: str | None
    unita_di_vendita: UnitaDiVendita
    dimensione: Annotated[Decimal, Field(gt=0)] | None
    """In `unita_base`; solo se la riga non la porta e il prodotto non è a peso."""
    unita_base: UnitaBase
    categoria: Categoria
    attributi: list[Attributo]
    gruppo_id: str | None
    """Id di un gruppo candidato, oppure `null` e `gruppo_nuovo`."""
    gruppo_nuovo: RispostaGruppoNuovo | None

    @model_validator(mode="after")
    def _un_solo_gruppo(self) -> Self:
        if (self.gruppo_id is None) == (self.gruppo_nuovo is None):
            raise ValueError("serve uno solo tra gruppo_id e gruppo_nuovo")
        return self


class RispostaRiga(_Schema):
    riga: int
    prodotto_id: str | None
    """Id di un candidato della riga, oppure `null` e `prodotto_nuovo`."""
    prodotto_nuovo: RispostaProdottoNuovo | None
    confidenza: Annotated[Decimal, Field(ge=0, le=1)]

    @model_validator(mode="after")
    def _una_sola_scelta(self) -> Self:
        if (self.prodotto_id is None) == (self.prodotto_nuovo is None):
            raise ValueError("serve uno solo tra prodotto_id e prodotto_nuovo")
        return self


class RispostaMatching(_Schema):
    righe: list[RispostaRiga]


def json_schema_risposta_matching() -> dict[str, Any]:
    """JSON Schema per lo structured output; ogni `Provider` lo adatta con `adatta_schema`."""
    return RispostaMatching.model_json_schema(mode="validation")


_RIGA = TypeAdapter(RispostaRiga)

# Dal percorso della prima violazione riconosciuta al motivo; le altre sono `SCHEMA_VIOLATO`.
_MOTIVI_PER_CAMPO = (
    ("prodotto_nuovo.categoria", MotivoRigaNonValida.CATEGORIA_FUORI_LISTA),
    ("prodotto_nuovo.attributi", MotivoRigaNonValida.ATTRIBUTO_FUORI_INSIEME),
    ("confidenza", MotivoRigaNonValida.CONFIDENZA_FUORI_INTERVALLO),
)


async def decidi_righe(
    provider: Provider, righe: Sequence[RigaDaDecidere], gruppi: Sequence[GruppoCandidato]
) -> EsitoMatchingModello:
    inizio = time.perf_counter()
    schema = json_schema_risposta_matching()
    modello = provider.modello
    costo = Decimal(0)
    decisioni: list[EsitoRiga] = []
    for primo in range(0, len(righe), RIGHE_PER_BLOCCO):
        blocco = _Blocco(righe[primo : primo + RIGHE_PER_BLOCCO], gruppi)
        risposta = await provider.genera([], blocco.prompt(), schema)
        modello = risposta.modello
        costo += _costo(risposta)
        decisioni += blocco.leggi(risposta)
    return EsitoMatchingModello(
        decisioni=tuple(decisioni),
        modello=modello,
        versione_prompt=VERSIONE_PROMPT_MATCHING,
        costo_usd=costo,
        tempo_s=time.perf_counter() - inizio,
    )


class _Blocco:
    def __init__(self, righe: Sequence[RigaDaDecidere], gruppi: Sequence[GruppoCandidato]) -> None:
        self.righe = list(righe)
        self.gruppi = {f"g{n}": g for n, g in enumerate(gruppi, start=1)}
        self._id_gruppo = {g.id: id_breve for id_breve, g in self.gruppi.items()}
        self.prodotti: dict[str, UUID] = {}
        self._id_prodotto: dict[UUID, str] = {}
        for riga in self.righe:
            for candidato in riga.candidati:
                if candidato.id not in self._id_prodotto:
                    id_breve = f"p{len(self.prodotti) + 1}"
                    self.prodotti[id_breve] = candidato.id
                    self._id_prodotto[candidato.id] = id_breve

    def leggi(self, risposta: RispostaProvider) -> list[EsitoRiga]:
        """Una decisione o un motivo per ogni riga del blocco, nell'ordine del blocco."""
        dati = json.loads(risposta.testo_json, parse_float=Decimal)
        per_numero: dict[int, list[Json]] = {}
        for elemento in dati["righe"]:
            numero = _numero_riga(elemento)
            if numero is not None:
                per_numero.setdefault(numero, []).append(elemento)
        esiti: list[EsitoRiga] = []
        for numero, riga in enumerate(self.righe, start=1):
            match per_numero.get(numero, []):
                case []:
                    esiti.append(RigaNonValida(MotivoRigaNonValida.RIGA_MANCANTE))
                case [elemento]:
                    esiti.append(self._valida(riga, numero, elemento))
                case _:
                    esiti.append(RigaNonValida(MotivoRigaNonValida.RIGA_RIPETUTA))
        return esiti

    def _valida(self, riga: RigaDaDecidere, numero: int, elemento: Json) -> EsitoRiga:
        try:
            letta = _RIGA.validate_python(elemento)
        except ValidationError as errore:
            # Niente `raise ... from`: la ValidationError porta i valori scritti dal modello.
            violazioni = violazioni_di(errore)
            return RigaNonValida(_motivo_di(violazioni), violazioni)
        if letta.prodotto_id is not None:
            prodotto = self.prodotti.get(letta.prodotto_id)
            if prodotto is None or prodotto not in {c.id for c in riga.candidati}:
                return RigaNonValida(MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO)
            return SceltaCandidato(prodotto, letta.confidenza)
        assert letta.prodotto_nuovo is not None  # garantito da `_una_sola_scelta`
        return self._prodotto_nuovo(riga, letta.prodotto_nuovo, letta.confidenza)

    def _prodotto_nuovo(
        self, riga: RigaDaDecidere, nuovo: RispostaProdottoNuovo, confidenza: Decimal
    ) -> EsitoRiga:
        a_peso = nuovo.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
        if (a_peso and nuovo.unita_base is not UnitaBase.KG) or (
            riga.dimensione is not None and riga.dimensione.unita_base is not nuovo.unita_base
        ):
            return RigaNonValida(MotivoRigaNonValida.UNITA_BASE_INCOERENTE)
        # La dimensione della regex vince; quella del modello vale solo se la riga non la porta.
        if a_peso:
            dimensione, stimata = None, False
        elif riga.dimensione is not None:
            dimensione, stimata = riga.dimensione.quantita, False
        else:
            dimensione, stimata = nuovo.dimensione, nuovo.dimensione is not None
        gruppo: UUID | GruppoNuovo
        if nuovo.gruppo_id is not None:
            scelto = self.gruppi.get(nuovo.gruppo_id)
            if scelto is None:
                return RigaNonValida(MotivoRigaNonValida.GRUPPO_NON_CANDIDATO)
            if scelto.unita_base is not nuovo.unita_base:
                return RigaNonValida(MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO)
            gruppo = scelto.id
        else:
            assert nuovo.gruppo_nuovo is not None  # garantito da `_un_solo_gruppo`
            gruppo = _gruppo_nuovo(nuovo.gruppo_nuovo, nuovo.categoria)
        return ProdottoNuovo(
            nome=nuovo.nome,
            marca=nuovo.marca,
            unita_di_vendita=nuovo.unita_di_vendita,
            dimensione=dimensione,
            dimensione_stimata=stimata,
            unita_base=nuovo.unita_base,
            categoria=nuovo.categoria,
            attributi=frozenset(nuovo.attributi),
            gruppo=gruppo,
            confidenza=confidenza,
        )

    def prompt(self) -> str:
        ingresso = {
            "gruppi": [
                {
                    "id": id_breve,
                    "nome": g.nome,
                    "categoria": g.categoria,
                    "unita_base": g.unita_base,
                }
                for id_breve, g in self.gruppi.items()
            ],
            "righe": [
                {
                    "riga": numero,
                    "testo_grezzo": riga.testo_grezzo,
                    "testo_normalizzato": riga.testo_normalizzato,
                    "catena": riga.catena,
                    "dimensione": _dimensione(riga.dimensione),
                    "candidati": [
                        {
                            "id": self._id_prodotto[c.id],
                            "nome": c.nome,
                            "marca": c.marca,
                            "formato": _dimensione(c.dimensione),
                            "gruppo": self._id_gruppo.get(c.gruppo_id) if c.gruppo_id else None,
                        }
                        for c in riga.candidati
                    ],
                }
                for numero, riga in enumerate(self.righe, start=1)
            ],
        }
        return f"{PROMPT_MATCHING}\nDATI:\n{json.dumps(ingresso, ensure_ascii=False)}"


def _dimensione(dimensione: DimensioneBase | None) -> dict[str, str] | None:
    if dimensione is None:
        return None
    return {"quantita": str(dimensione.quantita), "unita_base": dimensione.unita_base}


def _numero_riga(elemento: Json) -> int | None:
    """Il numero di riga di un elemento della risposta, se si legge; altrimenti l'elemento non si
    può attribuire a nessuna riga (e la riga risulterà mancante)."""
    if not isinstance(elemento, dict):
        return None
    numero = elemento.get("riga")
    return numero if isinstance(numero, int) and not isinstance(numero, bool) else None


def _motivo_di(violazioni: tuple[Violazione, ...]) -> MotivoRigaNonValida:
    for prefisso, motivo in _MOTIVI_PER_CAMPO:
        if any(v.percorso.startswith(prefisso) for v in violazioni):
            return motivo
    return MotivoRigaNonValida.SCHEMA_VIOLATO


def _gruppo_nuovo(risposta: RispostaGruppoNuovo, categoria: Categoria) -> GruppoNuovo:
    durata = CATEGORIE[categoria].durata_tipica_giorni
    if risposta.tipo_durata is not TipoDurata.DURATA_STIMATA:
        durata = None
    return GruppoNuovo(risposta.nome, categoria, risposta.tipo_durata, durata)


def _costo(risposta: RispostaProvider) -> Decimal:
    return costo_usd(risposta.modello, risposta.token_ingresso, risposta.token_uscita)
