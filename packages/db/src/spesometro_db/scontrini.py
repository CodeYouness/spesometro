"""Gli scontrini salvati di un utente: l'elenco di `/scontrini` e il riepilogo di uno (S6-2).

Sola lettura. Ogni query filtra per `user_id`: uno scontrino altrui e uno inesistente sono
indistinguibili per chi chiama.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from spesometro_core import StatoProvenienza
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import Product, Receipt, ReceiptLine

SCONTRINI_PER_VOLTA = 50


@dataclass(frozen=True, slots=True)
class ScontrinoInElenco:
    id: uuid.UUID
    # Come stampata (senza fuso).
    data_ora: datetime
    catena: str
    totale: Decimal


@dataclass(frozen=True, slots=True)
class RiepilogoScontrino:
    """Che cosa ha dato uno scontrino, dopo la conferma."""

    catena: str
    data_ora: datetime
    totale: Decimal
    # Righe che sono prodotti, e di queste quante non hanno ancora un prodotto del catalogo.
    prodotti: int
    da_riconoscere: int
    # Il gruppo di ogni prodotto riconosciuto dello scontrino: due latti diversi, due voci.
    gruppi: tuple[uuid.UUID, ...]
    # È l'unico scontrino dell'utente.
    primo: bool


async def scontrini_salvati(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    limite: int = SCONTRINI_PER_VOLTA,
    prima_di: ScontrinoInElenco | None = None,
) -> Sequence[ScontrinoInElenco]:
    """Dal più recente per data stampata. `prima_di`: l'ultimo già mostrato, per i successivi."""
    query = select(Receipt.id, Receipt.data_ora, Receipt.catena, Receipt.totale).where(
        Receipt.user_id == user_id
    )
    if prima_di is not None:
        query = query.where(
            tuple_(Receipt.data_ora, Receipt.id) < tuple_(prima_di.data_ora, prima_di.id)
        )
    righe = await session.execute(
        query.order_by(Receipt.data_ora.desc(), Receipt.id.desc()).limit(limite)
    )
    return [ScontrinoInElenco(*riga) for riga in righe]


async def riepilogo_scontrino(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> RiepilogoScontrino | None:
    """`None` per uno scontrino inesistente o di un altro utente."""
    scontrino = (
        await session.execute(
            select(Receipt.catena, Receipt.data_ora, Receipt.totale).where(
                Receipt.id == receipt_id, Receipt.user_id == user_id
            )
        )
    ).one_or_none()
    if scontrino is None:
        return None
    righe = (ReceiptLine.receipt_id == receipt_id) & (ReceiptLine.user_id == user_id)
    conteggi = (
        await session.execute(
            select(
                func.count().label("prodotti"),
                func.count().filter(ReceiptLine.product_id.is_(None)).label("da_riconoscere"),
            ).where(righe, ReceiptLine.non_prodotto.is_(False))
        )
    ).one()
    gruppi = await session.scalars(
        select(Product.group_id)
        .where(
            Product.user_id == user_id,
            Product.stato != StatoProvenienza.RIFIUTATO.value,
            Product.group_id.is_not(None),
            Product.id.in_(
                select(ReceiptLine.product_id).where(
                    righe,
                    ReceiptLine.non_prodotto.is_(False),
                    ReceiptLine.stato != StatoProvenienza.RIFIUTATO.value,
                )
            ),
        )
        .order_by(Product.id)
    )
    quanti = await session.scalar(
        select(func.count()).select_from(Receipt).where(Receipt.user_id == user_id)
    )
    return RiepilogoScontrino(
        catena=scontrino.catena,
        data_ora=scontrino.data_ora,
        totale=scontrino.totale,
        prodotti=conteggi.prodotti,
        da_riconoscere=conteggi.da_riconoscere,
        gruppi=tuple(g for g in gruppi if g is not None),
        primo=quanti == 1,
    )
