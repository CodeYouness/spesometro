"""Punto comune dei test `integration`: Postgres usa e getta in Docker (mai Supabase: ADR 0001).

Condiviso da `packages/db` e `apps/web`. Ogni test sotto una cartella `tests/integration/` riceve
il marcatore `integration` (fuori dal default; in CI nel job `integration`). Ai soli test
`integration` il blocco di rete (`--block-network`, in `addopts`) lascia passare 127.0.0.1, dove
ascolta il Postgres usa e getta: per tutti gli altri test la rete resta chiusa.
"""

import asyncio
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic import command
from alembic.config import Config

ALEMBIC_INI = Path(__file__).parent / "packages" / "db" / "alembic.ini"
# Postgres 17 con pgvector (estensione `vector`, migrazione 0008): su Supabase è disponibile.
IMMAGINE = "pgvector/pgvector:pg17"
PASSWORD = "test"
# Regex di pytest-recording (`re.match`): ancorata alla fine, 127.0.0.10 non passa.
HOST_DEL_POSTGRES = r"127\.0\.0\.1$"


def _sotto_tests_integration(item: pytest.Item) -> bool:
    if not item.path.is_relative_to(item.config.rootpath):
        return False
    parti = item.path.relative_to(item.config.rootpath).parts
    return any(a == "tests" and b == "integration" for a, b in zip(parti, parti[1:], strict=False))


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # `apps/api` prima di tutto, comunque si lanci pytest: la sua app monta NiceGUI una volta,
    # all'import, e la fixture `user` (`apps/web`) alla fine di ogni test ne azzera la
    # configurazione globale; da lì in poi quell'app non parte più.
    items.sort(key=lambda item: "apps/api/tests" not in item.path.as_posix())
    for item in items:
        if _sotto_tests_integration(item):
            item.add_marker(pytest.mark.integration)
        if item.get_closest_marker("integration") is not None:
            item.add_marker(pytest.mark.block_network(allowed_hosts=[HOST_DEL_POSTGRES]))


def _docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(scope="session")
def postgres_base_url() -> Iterator[str]:
    """URL `postgresql://` del server usa e getta (database `postgres`)."""
    nome = f"spesometro-test-{uuid.uuid4().hex[:8]}"
    _docker(
        "run", "-d", "--rm", "--name", nome,
        "-e", f"POSTGRES_PASSWORD={PASSWORD}",
        "-p", "127.0.0.1::5432",
        IMMAGINE,
    )  # fmt: skip
    try:
        porta = _docker("port", nome, "5432/tcp").splitlines()[0].rsplit(":", 1)[1]
        url = f"postgresql://postgres:{PASSWORD}@127.0.0.1:{porta}"
        scadenza = time.monotonic() + 60
        while True:
            try:
                asyncio.run(_execute(f"{url}/postgres", "SELECT 1"))
                break
            except (OSError, asyncpg.PostgresError):
                if time.monotonic() > scadenza:
                    raise
                time.sleep(0.5)
        yield url
    finally:
        # `-v`: senza, il volume anonimo dei dati (1,5 GB a sessione) resta sul disco.
        subprocess.run(["docker", "rm", "-f", "-v", nome], capture_output=True)


async def _execute(url: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


@pytest.fixture
def database_url(postgres_base_url: str) -> str:
    """Database vuoto e nuovo per ogni test."""
    nome = f"t_{uuid.uuid4().hex[:12]}"
    asyncio.run(_execute(f"{postgres_base_url}/postgres", f"CREATE DATABASE {nome}"))
    return f"{postgres_base_url}/{nome}"


@pytest.fixture
def sql(database_url: str) -> Callable[..., list[asyncpg.Record]]:
    def esegui(query: str, *args: Any) -> list[asyncpg.Record]:
        return asyncio.run(_execute(database_url, query, *args))

    return esegui


@pytest.fixture
def alembic_cfg(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DATABASE_URL", database_url)
    return Config(str(ALEMBIC_INI))


@pytest.fixture
def migrated(alembic_cfg: Config) -> Config:
    command.upgrade(alembic_cfg, "head")
    return alembic_cfg
