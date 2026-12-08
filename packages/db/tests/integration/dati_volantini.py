"""Aiuti dei test di embedding e chat: volantini e offerte sintetici, inseriti direttamente.

Si importa col nome dalla radice del repo, `packages.db.tests.integration.dati_volantini` (vedi
`dati_magazzino`).
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from spesometro_db.models import Flyer, Offer
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]


async def volantino(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    *,
    catena: str = "lidl",
    da: date,
    a: date,
    incluso: bool = True,
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(Flyer)
            .values(
                user_id=user_id,
                catena=catena,
                validita_da=da,
                validita_a=a,
                tipo="settimanale",
                sha256=uuid.uuid4().hex,
                numero_pagine=4,
                incluso=incluso,
            )
            .returning(Flyer.id)
        )


async def offerta(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
    testo: str,
    *,
    da: date,
    a: date,
    **campi: Any,
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "flyer_id": flyer_id,
        "pagina": 1,
        "testo_grezzo": testo,
        "prezzo_confezione": Decimal("1.29"),
        "validita_da": da,
        "validita_a": a,
        "fonte": "volantino",
        "fonte_id": flyer_id,
    } | campi
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Offer).values(**valori).returning(Offer.id))
