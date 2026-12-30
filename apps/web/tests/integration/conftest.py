"""Pagine del salvataggio scontrino con il Postgres usa e getta e lo Storage finto.

Il Postgres viene dal `conftest.py` alla radice (condiviso con `packages/db`). Qui il `user`
di NiceGUI viene ridefinito: prima di eseguire `nicegui_main.py` mette in `app.state` la
session factory del database migrato e lo Storage finto, che `nicegui_main.py` passa a
`mount_ui`. Il profilo dell'utente del login finto (`UID`) esiste già.
"""

import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from alembic.config import Config
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_web.storage import StorageFinto
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
TENTATIVI = 30  # pause da 0,1 s (0,05 per ciò che deve sparire)

type Fabbrica = async_sessionmaker[AsyncSession]


@pytest.fixture
async def fabbrica(migrated: Config, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
def storage() -> StorageFinto:
    return StorageFinto()


@pytest.fixture
def storage_volantini() -> StorageFinto:
    """Lo Storage finto del bucket `flyers`, distinto da quello degli scontrini."""
    return StorageFinto()


@pytest.fixture
async def _dipendenze_di_test(
    fabbrica: Fabbrica, storage: StorageFinto, storage_volantini: StorageFinto
) -> AsyncIterator[None]:
    await crea_profilo(fabbrica, UID)
    nicegui_app.state.dipendenze_di_test = (fabbrica, storage)
    nicegui_app.state.storage_volantini_di_test = storage_volantini
    yield
    del nicegui_app.state.dipendenze_di_test
    del nicegui_app.state.storage_volantini_di_test


@pytest.fixture
def user(_dipendenze_di_test: None, user: User, monkeypatch: pytest.MonkeyPatch) -> Iterator[User]:
    # `_dipendenze_di_test` prima: il main file le legge quando il `user` originale lo esegue.
    # Le attese di NiceGUI (0,3 e 0,15 s al più) non bastano a pagine che leggono e scrivono su
    # Postgres, su una macchina carica. Chi trova subito ciò che cerca non aspetta di più.
    for attesa in (User.should_see, User.should_not_see):
        monkeypatch.setitem(attesa.__kwdefaults__, "retries", TENTATIVI)
    yield user
