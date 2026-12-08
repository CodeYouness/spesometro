import asyncio
import contextlib
from collections.abc import AsyncIterator

import pytest
from spesometro_db import async_url, create_engine
from spesometro_db.engine import database_raggiungibile


def test_url_postgresql_diventa_asyncpg() -> None:
    url = async_url("postgresql://u:p@host:5432/db")
    assert url.drivername == "postgresql+asyncpg"
    assert url.port == 5432


def test_pool_size_massimo_cinque() -> None:
    engine = create_engine("postgresql://u:p@host:5432/db", pool_size=5)
    assert engine.pool.size() == 5
    with pytest.raises(ValueError):
        create_engine("postgresql://u:p@host:5432/db", pool_size=6)


def test_i_parametri_delle_query_non_finiscono_nei_messaggi_di_errore() -> None:
    # Un'eccezione di SQLAlchemy porterebbe righe, prezzi e date dello scontrino nei log.
    engine = create_engine("postgresql://u:p@host:5432/db")

    assert engine.sync_engine.hide_parameters is True


def test_il_comando_di_embedding_non_accetta_argomenti() -> None:
    from spesometro_db.embedding import main

    assert main(["altro"]) == 2


# --- `database_raggiungibile` per `/health` (guardrail S4, ticket 04) -------------------------


class _Connessione:
    def __init__(self, attesa: float = 0) -> None:
        self.attesa = attesa
        self.eseguite: list[str] = []

    async def execute(self, istruzione: object) -> None:
        await asyncio.sleep(self.attesa)
        self.eseguite.append(str(istruzione))


class _EngineFinto:
    """Solo ciò che usa `database_raggiungibile`: `connect()` come contesto asincrono."""

    def __init__(self, *, errore: BaseException | None = None, attesa: float = 0) -> None:
        self.errore = errore
        self.connessione = _Connessione(attesa)

    @contextlib.asynccontextmanager
    async def connect(self) -> AsyncIterator[_Connessione]:
        if self.errore is not None:
            raise self.errore
        yield self.connessione


async def test_col_database_che_risponde_e_raggiungibile() -> None:
    engine = _EngineFinto()

    assert await database_raggiungibile(engine, entro_s=1) is True  # type: ignore[arg-type]
    assert engine.connessione.eseguite == ["SELECT 1"]


async def test_un_errore_di_connessione_lo_rende_non_raggiungibile() -> None:
    engine = _EngineFinto(errore=OSError("connessione rifiutata"))

    assert await database_raggiungibile(engine, entro_s=1) is False  # type: ignore[arg-type]


async def test_oltre_il_timeout_non_e_raggiungibile() -> None:
    engine = _EngineFinto(attesa=10)

    async with asyncio.timeout(2):
        assert await database_raggiungibile(engine, entro_s=0.05) is False  # type: ignore[arg-type]


async def test_la_cancellazione_sale() -> None:
    engine = _EngineFinto(errore=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await database_raggiungibile(engine, entro_s=1)  # type: ignore[arg-type]
