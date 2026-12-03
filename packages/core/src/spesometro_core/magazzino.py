"""Magazzino ai livelli 0–1 come funzioni pure (SPEC §2.2; ADR 0005, 0009, 0022).

Dalle righe abbinate di un `ProductGroup` si ricavano gli acquisti (un giorno = un acquisto,
quantità sommate in `unità_base`) e dagli acquisti la stima scritta in `InventoryItem`. Nessuna
query e nessun orologio: le righe le legge il pacchetto del database.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.enumerazioni import (
    LivelloConfidenza,
    TipoDurata,
    UnitaBase,
    UnitaDiVendita,
)

# `scadenza_reale` senza data inserita a mano (in S2 non si inserisce): ADR 0022, punto 2.
DURATA_SCADENZA_REALE_GIORNI = 3
# Durata di ripiego: quella di `CATEGORIE[Categoria.ALTRO]` (30), non un numero ripetuto qui.


@dataclass(frozen=True, slots=True)
class RigaAcquistata:
    """Una riga di scontrino abbinata a un prodotto del gruppo, coi formati che servono."""

    quantita: Decimal  # `ReceiptLine.quantita` (pezzi o kg)
    unita_di_vendita: UnitaDiVendita  # del `Product`
    dimensione_base: Decimal | None  # del `Product`
    unita_base_prodotto: UnitaBase | None  # del `Product`
    unita_base_gruppo: UnitaBase  # del `ProductGroup`


def quantita_in_unita_base(riga: RigaAcquistata) -> Decimal | None:
    """Quantità della riga in `unità_base` del gruppo; `None` se la riga non conta.

    Righe senza prodotto, «non prodotto» e prodotti senza gruppo li esclude la query.
    """
    if riga.quantita <= 0 or riga.unita_base_prodotto not in (None, riga.unita_base_gruppo):
        return None
    if riga.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
        return riga.quantita
    if riga.dimensione_base is not None:
        return riga.quantita * riga.dimensione_base
    if riga.unita_base_gruppo is UnitaBase.PEZZO:
        return riga.quantita
    return None


@dataclass(frozen=True, slots=True)
class Acquisto:
    """Un giorno con almeno una riga valida del gruppo (GLOSSARY, «Acquisto»)."""

    giorno: date
    quantita: Decimal  # in `unità_base` del gruppo, > 0


def acquisti_per_giorno(righe: Iterable[tuple[date, Decimal]]) -> tuple[Acquisto, ...]:
    """Somma le quantità dello stesso giorno, anche di scontrini e catene diversi.

    Il giorno è la data di `receipt.data_ora`, già ora italiana come stampata.
    """
    per_giorno: dict[date, Decimal] = {}
    for giorno, quantita in righe:
        per_giorno[giorno] = per_giorno.get(giorno, Decimal(0)) + quantita
    return tuple(Acquisto(giorno, per_giorno[giorno]) for giorno in sorted(per_giorno))


@dataclass(frozen=True, slots=True)
class GruppoDaStimare:
    """Del `ProductGroup`, quanto serve alla stima."""

    tipo_durata: TipoDurata
    durata_tipica_giorni: int | None
    categoria: str | None  # testo come in `product_group`; può essere fuori lista


def durata_livello_0(gruppo: GruppoDaStimare) -> int | None:
    """Giorni dopo l'ultimo acquisto in cui il gruppo è ancora «in casa» al livello 0.

    `None` per `non_deperibile`: «consumo non ancora stimabile», mai finito.
    """
    if gruppo.tipo_durata is TipoDurata.NON_DEPERIBILE:
        return None
    if gruppo.tipo_durata is TipoDurata.SCADENZA_REALE:
        return DURATA_SCADENZA_REALE_GIORNI
    if gruppo.durata_tipica_giorni is not None:
        return gruppo.durata_tipica_giorni
    if gruppo.categoria in Categoria:
        durata = CATEGORIE[Categoria(gruppo.categoria)].durata_tipica_giorni
        if durata is not None:
            return durata
    # Categoria mancante, fuori lista o senza durata tipica (decisione 3 del 3/12): `altro`.
    return CATEGORIE[Categoria.ALTRO].durata_tipica_giorni


@dataclass(frozen=True, slots=True)
class Stima:
    """Quanto si scrive in `InventoryItem` per un gruppo; stato e residuo dipendono da «oggi»."""

    livello: int  # 0 o 1 in S2
    livello_confidenza: LivelloConfidenza
    data_ultimo_acquisto: date
    quantita_ultimo_acquisto: Decimal
    tasso_consumo: Decimal | None  # `unità_base`/giorno; None al livello 0
    # Durata usata al livello 0; None per `non_deperibile` e al livello 1.
    durata_stimata_giorni: int | None


def stima_del_gruppo(gruppo: GruppoDaStimare, acquisti: Sequence[Acquisto]) -> Stima | None:
    """Stima dagli acquisti di `acquisti_per_giorno` (giorni distinti, in ordine).

    1 acquisto → livello 0, `bassa`, con la durata della regola del livello 0. 2 o più → livello
    1, `media`, per qualunque `tipo_durata`: tasso = quantità di tutti gli acquisti tranne
    l'ultimo / giorni tra il primo e l'ultimo. Il livello 2 non esiste in S2 (ADR 0022, punto 3).
    Nessun acquisto → `None`: il gruppo non ha `InventoryItem`.
    """
    if not acquisti:
        return None
    primo, ultimo = acquisti[0], acquisti[-1]
    if len(acquisti) == 1:
        return Stima(
            livello=0,
            livello_confidenza=LivelloConfidenza.BASSA,
            data_ultimo_acquisto=ultimo.giorno,
            quantita_ultimo_acquisto=ultimo.quantita,
            tasso_consumo=None,
            durata_stimata_giorni=durata_livello_0(gruppo),
        )
    consumato = sum((a.quantita for a in acquisti[:-1]), Decimal(0))
    return Stima(
        livello=1,
        livello_confidenza=LivelloConfidenza.MEDIA,
        data_ultimo_acquisto=ultimo.giorno,
        quantita_ultimo_acquisto=ultimo.quantita,
        tasso_consumo=consumato / (ultimo.giorno - primo.giorno).days,
        durata_stimata_giorni=None,
    )
