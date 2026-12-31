"""Allo spegnimento dell'app il worker si ferma e poi l'engine condiviso viene chiuso.

Il database dei test è irraggiungibile (`DATABASE_URL` finto, rete bloccata): il worker parte
lo stesso, ogni suo giro fallisce senza fermarlo, e si ferma senza errori.
"""

import asyncio
import runpy

from fastapi.testclient import TestClient
from spesometro_api.main import app
from sqlalchemy.ext.asyncio import AsyncEngine


def test_l_engine_viene_chiuso_allo_spegnimento(monkeypatch) -> None:
    chiusure: list[AsyncEngine] = []
    originale = AsyncEngine.dispose

    async def spia(self: AsyncEngine, close: bool = True) -> None:
        chiusure.append(self)
        await originale(self, close)

    monkeypatch.setattr(AsyncEngine, "dispose", spia)

    with TestClient(app):
        assert not chiusure
    assert len(chiusure) == 1


def test_il_worker_parte_con_l_app_e_si_ferma_prima_della_chiusura_dell_engine(
    monkeypatch,
) -> None:
    worker_fermo_alla_chiusura: list[bool] = []
    originale = AsyncEngine.dispose

    async def spia(self: AsyncEngine, close: bool = True) -> None:
        worker_fermo_alla_chiusura.append(app.state.worker.done())
        await originale(self, close)

    monkeypatch.setattr(AsyncEngine, "dispose", spia)

    with TestClient(app) as client:
        # L'app risponde; il database no (503, guardrail S4).
        assert client.get("/health").json() == {"status": "db"}
        worker = app.state.worker
        # Con il database irraggiungibile il ciclo continua: nessun giro lo ha fermato.
        assert not worker.done()

    assert worker_fermo_alla_chiusura == [True]
    assert worker.cancelled()


def test_il_worker_e_un_task_asyncio() -> None:
    with TestClient(app):
        assert isinstance(app.state.worker, asyncio.Task)


def test_lo_spegnimento_non_aspetta_le_pagine_aperte(monkeypatch) -> None:
    # Senza limite uvicorn aspetta i WebSocket, e il worker non rimette in coda il suo `Job`.
    opzioni: dict[str, object] = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **altre: opzioni.update(altre))

    runpy.run_module("spesometro_api", run_name="__main__")

    assert opzioni["timeout_graceful_shutdown"] == 10
