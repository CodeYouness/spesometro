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
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.enumerazioni import Attributo, Catena, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.provider.base import Provider, RispostaProvider
from spesometro_core.provider.listino import costo_usd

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


EsitoRiga = SceltaCandidato | ProdottoNuovo


@dataclass(frozen=True)
class EsitoMatchingModello:
    decisioni: tuple[EsitoRiga, ...]  # una per riga, nell'ordine dell'ingresso
    modello: str
    versione_prompt: str
    costo_usd: Decimal  # somma di tutti i blocchi
    tempo_s: float  # orologio, dall'ingresso all'esito


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RispostaGruppoNuovo(_Schema):
    nome: str
    tipo_durata: TipoDurata


class RispostaProdottoNuovo(_Schema):
    nome: str
    marca: str | None
    unita_di_vendita: UnitaDiVendita
    dimensione: Decimal | None
    unita_base: UnitaBase
    categoria: Categoria
    attributi: list[Attributo]
    gruppo_id: str | None
    gruppo_nuovo: RispostaGruppoNuovo | None


class RispostaRiga(_Schema):
    riga: int
    prodotto_id: str | None
    prodotto_nuovo: RispostaProdottoNuovo | None
    confidenza: Decimal


class RispostaMatching(_Schema):
    righe: list[RispostaRiga]


def json_schema_risposta_matching() -> dict[str, Any]:
    return RispostaMatching.model_json_schema(mode="validation")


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
        letta = RispostaMatching.model_validate_json(risposta.testo_json)
        decisioni += [
            blocco.decisione(riga, letta_riga)
            for riga, letta_riga in zip(blocco.righe, letta.righe, strict=True)
        ]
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

    def decisione(self, riga: RigaDaDecidere, risposta: RispostaRiga) -> EsitoRiga:
        if risposta.prodotto_id is not None:
            return SceltaCandidato(self.prodotti[risposta.prodotto_id], risposta.confidenza)
        nuovo = risposta.prodotto_nuovo
        assert nuovo is not None
        if nuovo.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
            dimensione, stimata = None, False
        elif riga.dimensione is not None:
            dimensione, stimata = riga.dimensione.quantita, False
        else:
            dimensione, stimata = nuovo.dimensione, nuovo.dimensione is not None
        gruppo: UUID | GruppoNuovo
        if nuovo.gruppo_id is not None:
            gruppo = self.gruppi[nuovo.gruppo_id].id
        else:
            assert nuovo.gruppo_nuovo is not None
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
            confidenza=risposta.confidenza,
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


def _gruppo_nuovo(risposta: RispostaGruppoNuovo, categoria: Categoria) -> GruppoNuovo:
    durata = CATEGORIE[categoria].durata_tipica_giorni
    if risposta.tipo_durata is not TipoDurata.DURATA_STIMATA:
        durata = None
    return GruppoNuovo(risposta.nome, categoria, risposta.tipo_durata, durata)


def _costo(risposta: RispostaProvider) -> Decimal:
    return costo_usd(risposta.modello, risposta.token_ingresso, risposta.token_uscita)
