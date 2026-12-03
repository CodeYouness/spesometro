"""Aiuti dei test del magazzino: gruppi, prodotti, scontrini e righe sintetici.

Inseriti direttamente, come li lasciano il matching e la revisione. Con `--import-mode=importlib`
la cartella dei test non è nel `sys.path`: si importa col nome dalla radice del repo,
`packages.db.tests.integration.dati_magazzino`.
"""

import itertools
import uuid
from datetime import datetime
from decimal import Decimal

from spesometro_db import crea_profilo
from spesometro_db.models import Product, ProductGroup, Receipt, ReceiptLine
from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

# Un totale diverso per ogni scontrino: la chiave naturale del `Receipt` è unica anche con la
# stessa catena e la stessa ora.
_TOTALI = itertools.count(1)


async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def gruppo(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    *,
    nome: str = "latte",
    unita_base: str = "L",
    tipo_durata: str = "durata_stimata",
    durata_tipica_giorni: int | None = 7,
    categoria: str | None = "latte e panna",
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome=nome,
                categoria=categoria,
                unita_base=unita_base,
                tipo_durata=tipo_durata,
                durata_tipica_giorni=durata_tipica_giorni,
            )
            .returning(ProductGroup.id)
        )


async def prodotto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    group_id: uuid.UUID | None,
    *,
    nome: str = "Latte UHT 1 L",
    marca: str | None = None,
    unita_di_vendita: str = "pezzo",
    dimensione_base: Decimal | None = Decimal("1"),
    unita_base: str | None = "L",
    stato: str = "auto",
    dimensione_stimata: bool = False,
) -> uuid.UUID:
    """Un `Product`. A peso variabile: `unita_di_vendita="peso_variabile"`,
    `dimensione_base=None`, `unita_base="kg"`; a pezzo senza formato: `dimensione_base=None`."""
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(Product)
            .values(
                user_id=user_id,
                nome=nome,
                marca=marca,
                group_id=group_id,
                unita_di_vendita=unita_di_vendita,
                dimensione_base=dimensione_base,
                unita_base=unita_base,
                fonte="scontrino",
                stato=stato,
                confidenza=Decimal("0.900"),
                dimensione_stimata=dimensione_stimata,
            )
            .returning(Product.id)
        )


async def formato_originale(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    *,
    quantita: Decimal | None,
    unita: str | None,
) -> None:
    """Il formato come stampato (`dimensione_originale_quantita`/`_unita`) di un `Product`."""
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Product)
            .where(Product.user_id == user_id, Product.id == product_id)
            .values(dimensione_originale_quantita=quantita, dimensione_originale_unita=unita)
        )


async def scontrino(
    fabbrica: Fabbrica, user_id: uuid.UUID, *, data_ora: datetime, catena: str = "lidl"
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena=catena,
                data_ora=data_ora,
                totale=Decimal(next(_TOTALI)),
            )
            .returning(Receipt.id)
        )


async def riga(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
    product_id: uuid.UUID | None,
    *,
    quantita: Decimal = Decimal("1"),
    testo_grezzo: str = "LATTE UHT",
    non_prodotto: bool = False,
    prezzo: Decimal = Decimal("1.00"),
) -> uuid.UUID:
    """Una `ReceiptLine` abbinata a `product_id` (`None`: da abbinare o «non prodotto»); un
    reso ha `quantita` positiva e `prezzo` negativo."""
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ReceiptLine)
            .values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo_grezzo,
                quantita=quantita,
                prezzo=prezzo,
                product_id=product_id,
                non_prodotto=non_prodotto,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
            .returning(ReceiptLine.id)
        )


async def acquisto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    *,
    data_ora: datetime,
    quantita: Decimal = Decimal("1"),
    catena: str = "lidl",
    testo_grezzo: str = "LATTE UHT",
) -> uuid.UUID:
    """Uno scontrino con una sola riga abbinata a `product_id`; restituisce l'id della riga."""
    receipt_id = await scontrino(fabbrica, user_id, data_ora=data_ora, catena=catena)
    return await riga(
        fabbrica, user_id, receipt_id, product_id, quantita=quantita, testo_grezzo=testo_grezzo
    )
