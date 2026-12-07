"""Motore e sessioni async da `DATABASE_URL` (session pooler, porta 5432: ADR 0001)."""

import asyncio
import logging
import os

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

log = logging.getLogger(__name__)

POOL_SIZE_MAX = 5


def async_url(database_url: str) -> URL:
    """Converte `postgresql://…` nel dialetto asyncpg."""
    url = make_url(database_url)
    if url.drivername in {"postgresql", "postgres"}:
        url = url.set(drivername="postgresql+asyncpg")
    return url


def database_url_from_env() -> str:
    try:
        return os.environ["DATABASE_URL"]
    except KeyError:
        raise RuntimeError("DATABASE_URL non impostata") from None


def create_engine(
    database_url: str | None = None, *, pool_size: int = POOL_SIZE_MAX
) -> AsyncEngine:
    if not 1 <= pool_size <= POOL_SIZE_MAX:
        raise ValueError(f"pool_size deve essere tra 1 e {POOL_SIZE_MAX}")
    url = async_url(database_url or database_url_from_env())
    # `hide_parameters`: un'eccezione di SQLAlchemy non porta nei log i valori delle query
    # (righe, prezzi, date degli scontrini).
    return create_async_engine(
        url, pool_size=pool_size, max_overflow=0, pool_pre_ping=True, hide_parameters=True
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def database_raggiungibile(engine: AsyncEngine, *, entro_s: float) -> bool:
    """`SELECT 1` sull'engine entro `entro_s` secondi (attesa del pool compresa): `False` se
    fallisce o non risponde in tempo. `CancelledError` sale com'è."""
    try:
        async with asyncio.timeout(entro_s), engine.connect() as connessione:
            await connessione.execute(text("SELECT 1"))
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Solo il tipo: mai l'URL né le credenziali.
        log.warning("Database non raggiungibile: %s", type(errore).__name__)
        return False
    return True
