"""Aiuti dei test della lista ottimizzata: utenti, gruppi, prodotti, acquisti, offerte.

Inseriti come li lasciano matching e volantini. Si importano dalla radice del repo
(`apps.web.tests.integration.aiuti_lista`), come `aiuti_volantini`.
"""

import itertools
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from spesometro_db import crea_profilo
from spesometro_db.models import Flyer, Offer, Product, ProductGroup, Receipt, ReceiptLine
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

_TOTALI = itertools.count(1)


async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    uid = uuid.uuid4()
    await crea_profilo(fabbrica, uid)
    return uid


async def gruppo(fabbrica: Fabbrica, user_id: uuid.UUID, nome: str = "latte", **altri: Any):
    valori = {
        "user_id": user_id,
        "nome": nome,
        "categoria": "latte e panna",
        "unita_base": "L",
        "tipo_durata": "durata_stimata",
        "durata_tipica_giorni": 7,
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup).values(**valori).returning(ProductGroup.id)
        )


async def prodotto(fabbrica: Fabbrica, user_id: uuid.UUID, group_id: uuid.UUID, **altri: Any):
    valori = {
        "user_id": user_id,
        "nome": "Latte UHT 1 L",
        "group_id": group_id,
        "unita_di_vendita": "pezzo",
        "dimensione_base": Decimal("1"),
        "unita_base": "L",
        "fonte": "scontrino",
        "stato": "rivisto",
        "confidenza": Decimal("0.900"),
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def acquisto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    giorno: date,
    *,
    catena: str = "coop",
    quantita: str = "1",
    prezzo: str = "1.00",
) -> None:
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena=catena,
                data_ora=datetime(giorno.year, giorno.month, giorno.day, 18),
                totale=Decimal(next(_TOTALI)),
            )
            .returning(Receipt.id)
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo="RIGA",
                quantita=Decimal(quantita),
                prezzo=Decimal(prezzo),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )


async def offerta(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    catena: str = "lidl",
    prezzo_unitario: str = "0.50",
    unita: str = "L",
    da: date = date(2026, 11, 20),
    a: date = date(2026, 12, 31),
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        flyer_id = await session.scalar(
            insert(Flyer)
            .values(
                user_id=user_id,
                catena=catena,
                validita_da=da,
                validita_a=a,
                tipo="settimanale",
                sha256=uuid.uuid4().hex,
            )
            .returning(Flyer.id)
        )
        return await session.scalar(
            insert(Offer)
            .values(
                user_id=user_id,
                flyer_id=flyer_id,
                testo_grezzo="Latte 1 L",
                group_id=group_id,
                prezzo_confezione=Decimal(prezzo_unitario),
                prezzo_unitario=Decimal(prezzo_unitario),
                unita=unita,
                confezione_quantita=Decimal("1"),
                confezione_unita=unita,
                condizione="nessuna",
                validita_da=da,
                validita_a=a,
                fonte="volantino",
                stato="rivisto",
            )
            .returning(Offer.id)
        )
