"""Rigioco del matching su Postgres: il server usa e getta della `conftest.py` della radice.

Il comando riceve l'URL del server (database `postgres`) come lo riceverebbe dall'utente e ci
crea il suo database usa e getta. Golden set sintetico in una cartella temporanea (ADR 0011).
"""

import asyncio
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncpg
import pytest


@pytest.fixture
def url_server(postgres_base_url: str) -> str:
    return f"{postgres_base_url}/postgres"


@pytest.fixture
def database_del_rigioco(url_server: str) -> Callable[[], list[str]]:
    """I database `rigioco_*` presenti sul server (dopo un rigioco: nessuno)."""

    async def leggi() -> list[str]:
        connessione = await asyncpg.connect(url_server)
        try:
            righe = await connessione.fetch(
                "SELECT datname FROM pg_database WHERE datname LIKE 'rigioco\\_%'"
            )
        finally:
            await connessione.close()
        return [r["datname"] for r in righe]

    return lambda: asyncio.run(leggi())


@pytest.fixture
def senza_docker(url_server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dopo l'avvio del server (fatto dalla fixture della radice): nessun processo, quindi
    nemmeno `docker`, può partire dal comando."""

    def vietato(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"il comando ha lanciato un processo: {args}")

    monkeypatch.setattr(subprocess, "Popen", vietato)
    monkeypatch.setattr(subprocess, "run", vietato)
    monkeypatch.setattr("shutil.which", vietato)


class GoldenSintetico:
    def __init__(self, base: Path) -> None:
        self.golden = base / "golden"
        self.data = base / "data"
        self.predizioni = base / "predizioni"
        self._scrivi(self.golden / "testata.json", {"versione": "1", "data": "2026-11-25"})

    @staticmethod
    def _scrivi(percorso: Path, dati: dict[str, Any]) -> None:
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_text(json.dumps(dati))

    def scontrino(self, nome: str, data: str, righe: list[tuple[str, str, str]]) -> None:
        contenuto = {
            "catena": "lidl",
            "data": data,
            "ora": "09:12",
            "totale": "10.00",
            "righe": [
                {"testo_grezzo": testo, "quantita": quantita, "prezzo": prezzo}
                for testo, quantita, prezzo in righe
            ],
        }
        dati = {"immagine": f"scontrini/{nome}.jpg", "contenuto": contenuto}
        self._scrivi(self.golden / "scontrini" / f"{nome}.json", dati)

    def argomenti(self, url_server: str) -> list[str]:
        return [
            "matching",
            "--golden",
            str(self.golden),
            "--data",
            str(self.data),
            "--out",
            str(self.predizioni),
            "--database-url",
            url_server,
        ]


@pytest.fixture
def golden(tmp_path: Path) -> GoldenSintetico:
    return GoldenSintetico(tmp_path)
