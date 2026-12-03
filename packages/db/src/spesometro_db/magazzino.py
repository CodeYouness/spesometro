"""Magazzino nel database: acquisti per gruppo e ricalcolo di `inventory_item`.

Spec di magazzino-lista («Database»), ADR 0005, 0014 e 0022. Le regole sono quelle pure di
`spesometro_core.magazzino`; qui solo le query. Le funzioni ricevono la sessione e lavorano
dentro la transazione di chi chiama; ogni query filtra per `user_id` e nessuna è per gruppo.
"""

import uuid
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from spesometro_core import TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.magazzino import (
    Acquisto,
    GruppoDaStimare,
    RigaAcquistata,
    Stima,
    acquisti_per_giorno,
    quantita_in_unita_base,
    stima_del_gruppo,
)
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as insert_pg
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import InventoryItem, Product, ProductGroup, Receipt, ReceiptLine


async def acquisti_dei_gruppi(
    session: AsyncSession, *, user_id: uuid.UUID
) -> dict[uuid.UUID, tuple[Acquisto, ...]]:
    """Per ogni gruppo dell'utente con almeno una riga valida, gli acquisti per giorno in
    `unità_base` del gruppo (`acquisti_per_giorno`).

    Una sola query su righe, scontrini, prodotti e gruppi dell'utente. Il join esclude le righe
    senza prodotto e i prodotti senza gruppo; il filtro, le righe «non prodotto». Le righe che
    non si portano in `unità_base` (formato mancante o incompatibile) le scarta
    `quantita_in_unita_base`. Il giorno è la data di `receipt.data_ora`.
    """
    righe = await session.execute(
        select(
            ProductGroup.id.label("group_id"),
            Receipt.data_ora,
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
        .where(ReceiptLine.user_id == user_id, ReceiptLine.non_prodotto.is_(False))
    )
    per_gruppo: defaultdict[uuid.UUID, list[tuple[date, Decimal]]] = defaultdict(list)
    for r in righe:
        quantita = quantita_in_unita_base(
            RigaAcquistata(
                quantita=r.quantita,
                unita_di_vendita=UnitaDiVendita(r.unita_di_vendita),
                dimensione_base=r.dimensione_base,
                unita_base_prodotto=(
                    None if r.unita_base_prodotto is None else UnitaBase(r.unita_base_prodotto)
                ),
                unita_base_gruppo=UnitaBase(r.unita_base_gruppo),
            )
        )
        if quantita is not None:
            per_gruppo[r.group_id].append((r.data_ora.date(), quantita))
    return {group_id: acquisti_per_giorno(q) for group_id, q in per_gruppo.items()}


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


async def ricalcola_magazzino(session: AsyncSession, *, user_id: uuid.UUID) -> None:
    """Allinea `inventory_item` agli acquisti dell'utente: una riga per gruppo comprato, con la
    stima di `stima_del_gruppo`.

    Upsert su (`user_id`, `group_id`) delle sole righe nuove o con valori cambiati, confrontati
    alle scale delle colonne: rieseguita senza cambi non scrive nulla. Le righe dei gruppi senza
    più acquisti si eliminano. Tre letture (acquisti, gruppi, `inventory_item`) e al più due
    scritture, qualunque sia il numero dei gruppi.
    """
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
