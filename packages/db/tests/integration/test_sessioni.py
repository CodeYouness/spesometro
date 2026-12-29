"""Le sessioni aperte su Postgres (ADR 0042)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from spesometro_db import create_engine, create_session_factory
from spesometro_db.models import SessioneAccesso, User
from spesometro_db.sessioni import (
    SessioneAperta,
    elimina_sessione,
    leggi_sessione,
    pulisci_sessioni,
    salva_sessione,
)
from sqlalchemy import delete, func, select, update

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente

LOGIN = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
PRIMA = LOGIN - timedelta(seconds=1)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def aperta(fabbrica: Fabbrica, id_sessione: str = "s1") -> SessioneAperta:
    sessione = SessioneAperta(await utente(fabbrica), "a@b.it", LOGIN)
    await salva_sessione(fabbrica, id_sessione, sessione)
    return sessione


async def quante(fabbrica: Fabbrica) -> int | None:
    async with fabbrica() as session:
        return await session.scalar(select(func.count()).select_from(SessioneAccesso))


async def test_si_rilegge_uguale_solo_col_suo_id(fabbrica: Fabbrica) -> None:
    sessione = await aperta(fabbrica)

    assert await leggi_sessione(fabbrica, "s1", login_dopo=PRIMA) == sessione
    assert await leggi_sessione(fabbrica, "s2", login_dopo=PRIMA) is None


async def test_l_id_non_sta_nel_database(fabbrica: Fabbrica) -> None:
    id_sessione = str(uuid.uuid4())
    await aperta(fabbrica, id_sessione)

    async with fabbrica() as session:
        impronta = await session.scalar(select(SessioneAccesso.impronta))
    assert impronta is not None
    assert id_sessione not in impronta


async def test_un_nuovo_login_dallo_stesso_browser_sostituisce(fabbrica: Fabbrica) -> None:
    await aperta(fabbrica)
    nuova = await aperta(fabbrica)

    assert await leggi_sessione(fabbrica, "s1", login_dopo=PRIMA) == nuova
    assert await quante(fabbrica) == 1


async def test_scaduta_non_si_legge_e_la_pulizia_la_toglie(fabbrica: Fabbrica) -> None:
    await aperta(fabbrica)

    assert await leggi_sessione(fabbrica, "s1", login_dopo=LOGIN) is None
    await pulisci_sessioni(fabbrica, login_fino_a=PRIMA)
    assert await quante(fabbrica) == 1
    await pulisci_sessioni(fabbrica, login_fino_a=LOGIN)
    assert await quante(fabbrica) == 0


async def test_elimina_solo_quella_sessione(fabbrica: Fabbrica) -> None:
    await aperta(fabbrica, "s1")
    altra = await aperta(fabbrica, "s2")

    await elimina_sessione(fabbrica, "s1")

    assert await leggi_sessione(fabbrica, "s1", login_dopo=PRIMA) is None
    assert await leggi_sessione(fabbrica, "s2", login_dopo=PRIMA) == altra


async def test_senza_utente_la_sessione_sparisce(fabbrica: Fabbrica) -> None:
    sessione = await aperta(fabbrica)

    async with fabbrica() as session, session.begin():
        await session.execute(delete(User).where(User.id == sessione.user_id))

    assert await quante(fabbrica) == 0


async def test_la_sessione_di_un_conto_bloccato_non_si_legge(fabbrica: Fabbrica) -> None:
    sessione = await aperta(fabbrica)
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(User).where(User.id == sessione.user_id).values(bloccato_il=LOGIN)
        )

    assert await leggi_sessione(fabbrica, "s1", login_dopo=PRIMA) is None
