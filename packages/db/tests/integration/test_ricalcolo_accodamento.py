"""Accodamento dei `Job` `ricalcolo_magazzino`: notturno per tutti gli utenti e «Ricalcola ora»
(ticket 04 di magazzino-completo, ADR 0029 punto 6).

Postgres usa e getta, condiviso con altri test: gli utenti di altri test possono esistere, quindi
si contano solo i `Job` degli utenti creati qui.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from spesometro_core import StatoJob
from spesometro_db import create_engine, create_session_factory
from spesometro_db.magazzino import (
    TIPO_RICALCOLO_MAGAZZINO,
    accoda_ricalcoli_notturni,
    accoda_ricalcolo,
)
from spesometro_db.models import Job, User
from sqlalchemy import func, select, update

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente

OGGI = date(2026, 12, 6)
DOMANI = date(2026, 12, 7)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=3)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _notturni(fabbrica: Fabbrica, giorno: date) -> int:
    async with fabbrica() as session, session.begin():
        return await accoda_ricalcoli_notturni(session, giorno=giorno)


async def _ricalcolo(fabbrica: Fabbrica, user_id: uuid.UUID, giorno: date) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await accoda_ricalcolo(session, user_id=user_id, giorno=giorno)


async def _job(fabbrica: Fabbrica, *utenti: uuid.UUID) -> list[tuple[uuid.UUID, str, dict, str]]:
    async with fabbrica() as session:
        righe = await session.execute(
            select(Job.user_id, Job.tipo, Job.payload, Job.stato)
            .where(Job.user_id.in_(utenti))
            .order_by(Job.creato_il, Job.id)
        )
        return [tuple(r) for r in righe]  # type: ignore[misc]


async def test_un_job_notturno_per_utente_e_nessun_doppione(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)

    assert await _notturni(fabbrica, OGGI) >= 2
    attesi = {
        (u, TIPO_RICALCOLO_MAGAZZINO, (("giorno", "2026-12-06"),), "pending") for u in (io, altro)
    }
    assert {(u, t, tuple(p.items()), s) for u, t, p, s in await _job(fabbrica, io, altro)} == (
        attesi
    )
    # Secondo giro, o un riavvio: nulla, qualunque sia lo stato dei `Job` già accodati.
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job).where(Job.user_id == io).values(stato=StatoJob.DONE.value)
        )
    assert await _notturni(fabbrica, OGGI) == 0
    assert len(await _job(fabbrica, io, altro)) == 2


async def test_un_conto_bloccato_non_ha_il_ricalcolo_notturno(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    async with fabbrica() as session, session.begin():
        await session.execute(update(User).where(User.id == io).values(bloccato_il=func.now()))

    await _notturni(fabbrica, OGGI)

    assert await _job(fabbrica, io) == []


async def _chiudi(fabbrica: Fabbrica, user_id: uuid.UUID) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job).where(Job.user_id == user_id).values(stato=StatoJob.DONE.value)
        )


async def test_il_giorno_dopo_si_accoda_di_nuovo(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _notturni(fabbrica, OGGI)
    await _chiudi(fabbrica, io)

    assert await _notturni(fabbrica, DOMANI) >= 1
    assert [p["giorno"] for _, _, p, _ in await _job(fabbrica, io)] == [
        "2026-12-06",
        "2026-12-07",
    ]


async def test_recupera_gli_utenti_senza_job_del_giorno(fabbrica: Fabbrica) -> None:
    """Un utente con già il ricalcolo del giorno (anche da «Ricalcola ora») non ne riceve un
    altro; uno nato dopo la pianificazione lo riceve al giro dopo un riavvio."""
    io = await utente(fabbrica)
    await _ricalcolo(fabbrica, io, OGGI)
    await _notturni(fabbrica, OGGI)
    nuovo = await utente(fabbrica)

    assert await _notturni(fabbrica, OGGI) == 1
    assert len(await _job(fabbrica, io)) == 1
    assert len(await _job(fabbrica, nuovo)) == 1


@pytest.mark.parametrize("stato", [StatoJob.PENDING, StatoJob.RUNNING])
async def test_chi_ha_un_ricalcolo_aperto_di_un_altro_giorno_non_ne_riceve_un_altro(
    fabbrica: Fabbrica, stato: StatoJob
) -> None:
    """«Ricalcola ora» prima di mezzanotte (payload di ieri) ancora aperto alle 3: il notturno
    salta l'utente, come farebbe `accoda_ricalcolo`. Chiuso quello, il giro dopo lo accoda."""
    io, altro = await utente(fabbrica), await utente(fabbrica)
    aperto = await _ricalcolo(fabbrica, io, OGGI)
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == aperto).values(stato=stato.value))

    await _notturni(fabbrica, DOMANI)

    assert [(p, s) for _, _, p, s in await _job(fabbrica, io)] == [
        ({"giorno": "2026-12-06"}, stato.value)
    ]
    assert len(await _job(fabbrica, altro)) == 1
    # Ricalcola ora ritrova quello aperto: sempre un solo ricalcolo aperto per utente.
    assert await _ricalcolo(fabbrica, io, DOMANI) == aperto

    await _chiudi(fabbrica, io)
    await _notturni(fabbrica, DOMANI)

    assert [(p, s) for _, _, p, s in await _job(fabbrica, io)] == [
        ({"giorno": "2026-12-06"}, "done"),
        ({"giorno": "2026-12-07"}, "pending"),
    ]


async def test_due_pianificazioni_concorrenti_non_fanno_doppioni(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)

    await asyncio.gather(_notturni(fabbrica, OGGI), _notturni(fabbrica, OGGI))

    assert len(await _job(fabbrica, io)) == 1


async def test_ricalcola_ora_non_accoda_doppioni(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)

    primo = await _ricalcolo(fabbrica, io, OGGI)
    # Pending: lo stesso id, anche per un altro giorno.
    assert await _ricalcolo(fabbrica, io, DOMANI) == primo
    # Running: ancora lo stesso.
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job).where(Job.id == primo).values(stato=StatoJob.RUNNING.value)
        )
    assert await _ricalcolo(fabbrica, io, OGGI) == primo
    # Un altro utente ha il suo.
    assert await _ricalcolo(fabbrica, altro, OGGI) != primo
    # Chiuso: se ne accoda uno nuovo.
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == primo).values(stato=StatoJob.DONE.value))
    secondo = await _ricalcolo(fabbrica, io, OGGI)

    assert secondo != primo
    assert [(p, s) for _, _, p, s in await _job(fabbrica, io)] == [
        ({"giorno": "2026-12-06"}, "done"),
        ({"giorno": "2026-12-06"}, "pending"),
    ]


async def test_due_clic_concorrenti_danno_un_solo_job(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)

    primo, secondo = await asyncio.gather(
        _ricalcolo(fabbrica, io, OGGI), _ricalcolo(fabbrica, io, OGGI)
    )

    assert primo == secondo
    assert len(await _job(fabbrica, io)) == 1
