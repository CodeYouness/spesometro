"""Magazzino nel database: acquisti per gruppo, ricalcolo di `inventory_item` e lettura per le
pagine.

Spec di magazzino-lista («Database»), ADR 0005, 0014 e 0022. Le regole sono quelle pure di
`spesometro_core.magazzino`; qui solo le query. Le funzioni ricevono la sessione e lavorano
dentro la transazione di chi chiama; ogni query filtra per `user_id` e nessuna è per gruppo.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from spesometro_core import (
    Catena,
    LivelloConfidenza,
    StatoProvenienza,
    TipoDurata,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.magazzino import (
    Acquisto,
    GruppoDaStimare,
    RigaAcquistata,
    Stima,
    acquisti_per_giorno,
    quantita_in_unita_base,
    stima_del_gruppo,
)
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as insert_pg
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import InventoryItem, Product, ProductGroup, Receipt, ReceiptLine


async def acquisti_dei_gruppi(
    session: AsyncSession, *, user_id: uuid.UUID
) -> dict[uuid.UUID, tuple[Acquisto, ...]]:
    """Per ogni gruppo dell'utente con almeno una riga valida, gli acquisti per giorno in
    `unità_base` del gruppo (`acquisti_per_giorno`).

    Una sola query su righe, scontrini, prodotti e gruppi dell'utente (`_righe_valide`).
    """
    return {
        group_id: _acquisti(righe)
        for group_id, righe in _per_gruppo(await _righe_valide(session, user_id=user_id)).items()
    }


@dataclass(frozen=True, slots=True)
class _RigaValida:
    """Una riga che conta negli acquisti del suo gruppo, con scontrino e prodotto."""

    group_id: uuid.UUID
    receipt_id: uuid.UUID
    data_ora: datetime
    catena: Catena
    product_id: uuid.UUID
    nome_prodotto: str
    marca: str | None
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    unita_di_vendita: UnitaDiVendita
    quantita: Decimal  # `ReceiptLine.quantita`: pezzi, o kg a peso variabile
    quantita_in_unita_base: Decimal  # > 0, in `unità_base` del gruppo
    prodotto_non_rivisto: bool  # `auto`, o formato stimato


def _per_gruppo(righe: Iterable[_RigaValida]) -> dict[uuid.UUID, list[_RigaValida]]:
    per_gruppo: defaultdict[uuid.UUID, list[_RigaValida]] = defaultdict(list)
    for r in righe:
        per_gruppo[r.group_id].append(r)
    return per_gruppo


def _acquisti(righe: Iterable[_RigaValida]) -> tuple[Acquisto, ...]:
    return acquisti_per_giorno((r.data_ora.date(), r.quantita_in_unita_base) for r in righe)


async def _righe_valide(session: AsyncSession, *, user_id: uuid.UUID) -> list[_RigaValida]:
    """Le righe valide dell'utente (spec, «Quantità di una riga in `unità_base`»), di tutti i
    gruppi, in una sola query su righe, scontrini, prodotti e gruppi.

    Il join esclude le righe senza prodotto e i prodotti senza gruppo; il filtro, le righe «non
    prodotto» e i resi. Le righe che non si portano in `unità_base` (formato mancante o
    incompatibile) le scarta `quantita_in_unita_base`. Il giorno di un acquisto è la data di
    `receipt.data_ora`.

    Un reso è una riga con `quantita` positiva e `prezzo` negativo, abbinata come un prodotto:
    non è un acquisto e non può essere l'ultimo acquisto (revisione di magazzino-lista). Limite:
    il reso non toglie nulla all'acquisto originale, che resta con la quantità comprata.
    """
    righe = await session.execute(
        select(
            ProductGroup.id.label("group_id"),
            Receipt.id.label("receipt_id"),
            Receipt.data_ora,
            Receipt.catena,
            Product.id.label("product_id"),
            Product.nome,
            Product.marca,
            Product.dimensione_originale_quantita,
            Product.dimensione_originale_unita,
            Product.stato,
            Product.dimensione_stimata,
            ReceiptLine.quantita,
            Product.unita_di_vendita,
            Product.dimensione_base,
            Product.unita_base.label("unita_base_prodotto"),
            ProductGroup.unita_base.label("unita_base_gruppo"),
        )
        .select_from(ReceiptLine)
        .join(
            Receipt,
            (Receipt.user_id == ReceiptLine.user_id) & (Receipt.id == ReceiptLine.receipt_id),
        )
        .join(
            Product,
            (Product.user_id == ReceiptLine.user_id) & (Product.id == ReceiptLine.product_id),
        )
        .join(
            ProductGroup,
            (ProductGroup.user_id == Product.user_id) & (ProductGroup.id == Product.group_id),
        )
        .where(
            ReceiptLine.user_id == user_id,
            ReceiptLine.non_prodotto.is_(False),
            ReceiptLine.prezzo >= 0,
        )
    )
    valide = []
    for r in righe:
        unita_di_vendita = UnitaDiVendita(r.unita_di_vendita)
        quantita = quantita_in_unita_base(
            RigaAcquistata(
                quantita=r.quantita,
                unita_di_vendita=unita_di_vendita,
                dimensione_base=r.dimensione_base,
                unita_base_prodotto=(
                    None if r.unita_base_prodotto is None else UnitaBase(r.unita_base_prodotto)
                ),
                unita_base_gruppo=UnitaBase(r.unita_base_gruppo),
            )
        )
        if quantita is not None:
            valide.append(
                _RigaValida(
                    group_id=r.group_id,
                    receipt_id=r.receipt_id,
                    data_ora=r.data_ora,
                    catena=Catena(r.catena),
                    product_id=r.product_id,
                    nome_prodotto=r.nome,
                    marca=r.marca,
                    dimensione_originale_quantita=r.dimensione_originale_quantita,
                    dimensione_originale_unita=r.dimensione_originale_unita,
                    unita_di_vendita=unita_di_vendita,
                    quantita=r.quantita,
                    quantita_in_unita_base=quantita,
                    prodotto_non_rivisto=(
                        r.stato == StatoProvenienza.AUTO.value or r.dimensione_stimata
                    ),
                )
            )
    return valide


# Scale delle colonne di `inventory_item`: `quantita_ultimo_acquisto` `numeric(10,3)`,
# `tasso_consumo` `numeric(10,4)`.
_SCALA_QUANTITA = Decimal("0.001")
_SCALA_TASSO = Decimal("0.0001")
_COLONNE_DELLA_STIMA = (
    "data_ultimo_acquisto",
    "quantita_ultimo_acquisto",
    "tasso_consumo",
    "durata_stimata_giorni",
    "livello",
    "livello_confidenza",
)


def _colonne_della_stima() -> list[Any]:
    return [getattr(InventoryItem, colonna) for colonna in _COLONNE_DELLA_STIMA]


def _alla_scala(valore: Decimal, scala: Decimal) -> Decimal:
    """`valore` (positivo) arrotondato come lo arrotonda Postgres (metà lontano da zero); mai 0:
    un consumo o un acquisto più piccolo della scala resta il più piccolo valore positivo."""
    return max(valore.quantize(scala, rounding=ROUND_HALF_UP), scala)


def _valori_della_stima(stima: Stima) -> dict[str, Any]:
    """Le colonne di `inventory_item` scritte dal ricalcolo, alle scale delle colonne.
    `probabilmente_finito` e `scadenza_reale` non ci sono: restano al default (ADR 0022)."""
    return {
        "data_ultimo_acquisto": stima.data_ultimo_acquisto,
        "quantita_ultimo_acquisto": _alla_scala(stima.quantita_ultimo_acquisto, _SCALA_QUANTITA),
        "tasso_consumo": (
            None if stima.tasso_consumo is None else _alla_scala(stima.tasso_consumo, _SCALA_TASSO)
        ),
        "durata_stimata_giorni": stima.durata_stimata_giorni,
        "livello": stima.livello,
        "livello_confidenza": stima.livello_confidenza.value,
    }


# Classe del lock di transazione del ricalcolo (primo argomento di `pg_advisory_xact_lock`):
# tiene questo lock separato da altri lock consultivi con chiavi a 32 bit. «MAGA» in ASCII.
CLASSE_LOCK_RICALCOLO = 0x4D41_4741


def chiave_lock_ricalcolo(user_id: uuid.UUID) -> int:
    """Secondo argomento di `pg_advisory_xact_lock`: i primi 4 byte dell'`user_id`, come
    intero a 32 bit con segno. Stabile tra processi e riavvii (non `hash()`); due utenti con la
    stessa chiave si metterebbero solo in fila."""
    return int.from_bytes(user_id.bytes[:4], "big", signed=True)


async def ricalcola_magazzino(session: AsyncSession, *, user_id: uuid.UUID) -> None:
    """Allinea `inventory_item` agli acquisti dell'utente: una riga per gruppo comprato, con la
    stima di `stima_del_gruppo`.

    Prima istruzione: il lock di transazione dell'utente (`pg_advisory_xact_lock`), così due
    ricalcoli dello stesso utente si mettono in fila e il secondo legge quanto ha scritto il
    primo, invece di sovrascriverlo con una lettura vecchia. Si libera al commit o al rollback.

    Upsert su (`user_id`, `group_id`) delle sole righe nuove o con valori cambiati, confrontati
    alle scale delle colonne: rieseguita senza cambi non scrive nulla. Le righe dei gruppi senza
    più acquisti si eliminano. Il lock, tre letture (acquisti, gruppi, `inventory_item`) e al
    più due scritture, qualunque sia il numero dei gruppi.
    """
    await session.execute(
        select(func.pg_advisory_xact_lock(CLASSE_LOCK_RICALCOLO, chiave_lock_ricalcolo(user_id)))
    )
    stime = await _stime_dei_gruppi(session, user_id=user_id)
    attuali = {
        r.group_id: {colonna: getattr(r, colonna) for colonna in _COLONNE_DELLA_STIMA}
        for r in await session.execute(
            select(InventoryItem.group_id, *_colonne_della_stima()).where(
                InventoryItem.user_id == user_id
            )
        )
    }
    senza_acquisti = attuali.keys() - stime.keys()
    if senza_acquisti:
        await session.execute(
            delete(InventoryItem).where(
                InventoryItem.user_id == user_id, InventoryItem.group_id.in_(senza_acquisti)
            )
        )
    voci = [
        {"user_id": user_id, "group_id": group_id, **valori}
        for group_id, valori in stime.items()
        if attuali.get(group_id) != valori
    ]
    if voci:
        inserisci = insert_pg(InventoryItem).values(voci)
        await session.execute(
            inserisci.on_conflict_do_update(
                index_elements=[InventoryItem.user_id, InventoryItem.group_id],
                set_={colonna: inserisci.excluded[colonna] for colonna in _COLONNE_DELLA_STIMA},
            )
        )


async def _stime_dei_gruppi(
    session: AsyncSession, *, user_id: uuid.UUID
) -> dict[uuid.UUID, dict[str, Any]]:
    """Per ogni gruppo dell'utente con acquisti, i valori della sua stima per `inventory_item`."""
    acquisti = await acquisti_dei_gruppi(session, user_id=user_id)
    if not acquisti:
        return {}
    gruppi = await session.execute(
        select(
            ProductGroup.id,
            ProductGroup.tipo_durata,
            ProductGroup.durata_tipica_giorni,
            ProductGroup.categoria,
        ).where(ProductGroup.user_id == user_id, ProductGroup.id.in_(list(acquisti)))
    )
    stime = {}
    for g in gruppi:
        stima = stima_del_gruppo(
            GruppoDaStimare(TipoDurata(g.tipo_durata), g.durata_tipica_giorni, g.categoria),
            acquisti[g.id],
        )
        if stima is not None:
            stime[g.id] = _valori_della_stima(stima)
    return stime


@dataclass(frozen=True, slots=True)
class UltimoAcquisto:
    """Promemoria del prodotto comprato l'ultima volta (user story 6; decisione 6 del 3/12)."""

    catena: Catena
    nome_prodotto: str
    marca: str | None
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    unita_di_vendita: UnitaDiVendita
    # Le quantità delle righe di quel prodotto in quello scontrino: pezzi, o kg a peso variabile.
    quantita: Decimal


@dataclass(frozen=True, slots=True)
class VoceMagazzino:
    """Un gruppo con `InventoryItem`, con quanto serve alle pagine `/magazzino` e `/lista`."""

    group_id: uuid.UUID
    nome_gruppo: str
    unita_base: UnitaBase
    tipo_durata: TipoDurata
    stima: Stima  # ricostruita dalle colonne di `inventory_item`
    # Acquisti del gruppo (giorni distinti): per `stima_provvisoria` (decisione 2 del 3/12).
    numero_acquisti: int
    ultimo_acquisto: UltimoAcquisto
    non_rivisto: bool


async def voci_magazzino(session: AsyncSession, *, user_id: uuid.UUID) -> list[VoceMagazzino]:
    """Gli `InventoryItem` dell'utente col loro gruppo, l'ultimo acquisto e il segno «non
    rivisto», in ordine qualunque (lo decidono le pagine).

    Due query, qualunque sia il numero dei gruppi: le righe valide (`_righe_valide`) e
    `inventory_item` col gruppo. Un `InventoryItem` senza righe valide (rimasto da un ricalcolo
    fallito) non si restituisce: il prossimo ricalcolo lo elimina. «Non rivisto» si legge dai
    prodotti al momento, non da `inventory_item`: dopo una conferma cambia senza ricalcolo.
    """
    righe_per_gruppo = _per_gruppo(await _righe_valide(session, user_id=user_id))
    if not righe_per_gruppo:
        return []
    voci = await session.execute(
        select(
            InventoryItem.group_id,
            ProductGroup.nome,
            ProductGroup.unita_base,
            ProductGroup.tipo_durata,
            *_colonne_della_stima(),
        )
        .join(
            ProductGroup,
            (ProductGroup.user_id == InventoryItem.user_id)
            & (ProductGroup.id == InventoryItem.group_id),
        )
        .where(
            InventoryItem.user_id == user_id,
            InventoryItem.group_id.in_(list(righe_per_gruppo)),
            # Sempre scritte dal ricalcolo; nullable solo nello schema.
            InventoryItem.data_ultimo_acquisto.is_not(None),
            InventoryItem.quantita_ultimo_acquisto.is_not(None),
        )
    )
    return [
        VoceMagazzino(
            group_id=v.group_id,
            nome_gruppo=v.nome,
            unita_base=UnitaBase(v.unita_base),
            tipo_durata=TipoDurata(v.tipo_durata),
            stima=Stima(
                livello=v.livello,
                livello_confidenza=LivelloConfidenza(v.livello_confidenza),
                data_ultimo_acquisto=v.data_ultimo_acquisto,
                quantita_ultimo_acquisto=v.quantita_ultimo_acquisto,
                tasso_consumo=v.tasso_consumo,
                durata_stimata_giorni=v.durata_stimata_giorni,
            ),
            numero_acquisti=len(_acquisti(righe_per_gruppo[v.group_id])),
            ultimo_acquisto=_ultimo_acquisto(righe_per_gruppo[v.group_id]),
            # Solo i prodotti, non gli alias (decisione 4 del 3/12).
            non_rivisto=any(r.prodotto_non_rivisto for r in righe_per_gruppo[v.group_id]),
        )
        for v in voci
    ]


def _ultimo_acquisto(righe: Sequence[_RigaValida]) -> UltimoAcquisto:
    """Dallo scontrino più tardo con righe valide del gruppo (`data_ora`, a parità l'id), il
    prodotto con la quantità maggiore in `unità_base` (a parità il nome, poi l'id); la quantità
    è la somma delle sue righe in quello scontrino (decisione 6 del 3/12)."""
    receipt_id = max(righe, key=lambda r: (r.data_ora, r.receipt_id)).receipt_id
    per_prodotto: defaultdict[uuid.UUID, list[_RigaValida]] = defaultdict(list)
    for r in righe:
        if r.receipt_id == receipt_id:
            per_prodotto[r.product_id].append(r)
    del_prodotto = min(
        per_prodotto.values(),
        key=lambda rr: (
            -sum(r.quantita_in_unita_base for r in rr),
            rr[0].nome_prodotto,
            rr[0].product_id,
        ),
    )
    r = del_prodotto[0]
    return UltimoAcquisto(
        catena=r.catena,
        nome_prodotto=r.nome_prodotto,
        marca=r.marca,
        dimensione_originale_quantita=r.dimensione_originale_quantita,
        dimensione_originale_unita=r.dimensione_originale_unita,
        unita_di_vendita=r.unita_di_vendita,
        quantita=sum((r.quantita for r in del_prodotto), Decimal(0)),
    )
