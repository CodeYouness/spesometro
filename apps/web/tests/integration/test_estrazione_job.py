"""Il worker estrae: dalla coda alla bozza (ticket 05).

Postgres usa e getta, Storage finto, `ProviderFinto` con la risposta del JSON sintetico.
Si guarda ciò che c'è nel database e nello Storage dopo un passo del worker.
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from spesometro_core.estrazione_scontrino import VERSIONE_PROMPT
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import JobPreso, accoda, crea_profilo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.salvataggio.worker import Worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"

type Fabbrica = async_sessionmaker[AsyncSession]


def _json(nome: str) -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


async def _carica(
    fabbrica: Fabbrica, storage: StorageFinto, nome: str = "semplice.png"
) -> uuid.UUID:
    await crea_profilo(fabbrica, UID)
    return await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / nome).read_bytes(),
        content_type="image/png",
    )


async def _job(fabbrica: Fabbrica, job_id: uuid.UUID) -> RowMapping:
    async with fabbrica() as session:
        risultato = await session.execute(
            text("SELECT stato, risultato, errore FROM job WHERE id = :id"), {"id": job_id}
        )
        return risultato.mappings().one()


async def test_dopo_un_passo_del_worker_il_job_e_una_bozza_da_confermare(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _carica(fabbrica, storage)
    contenuto = storage.oggetti[f"{UID}/{job_id}"]
    provider = ProviderFinto([risposta_finta(_json("semplice.json"))])
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )

    assert await worker.passo() is True

    job = await _job(fabbrica, job_id)
    assert job["stato"] == "done"
    risultato = job["risultato"]
    assert risultato["esito"] == "da_confermare"
    assert risultato["estrazione_grezza"] == _json("semplice.json")
    assert risultato["modello"] == "claude-haiku-5-5"
    assert risultato["versione_prompt"] == VERSIONE_PROMPT
    assert Decimal(risultato["discrepanza"]) == 0
    assert risultato["tentativi"] == 1
    assert Decimal(risultato["costo_usd"]) > 0
    # L'originale resta fino alla conferma (o allo scarto, alla scadenza, al fallimento).
    assert storage.oggetti == {f"{UID}/{job_id}": contenuto}
    assert len(provider.chiamate) == 1


async def test_con_la_coda_vuota_il_passo_non_fa_nulla(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        orologio=lambda: ADESSO,
    )

    assert await worker.passo() is False


async def test_un_job_di_un_altro_tipo_non_viene_preso(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await crea_profilo(fabbrica, UID)
    altro = await accoda(fabbrica, user_id=UID, tipo="ricalcolo_notturno", payload=None)
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        orologio=lambda: ADESSO,
    )

    assert await worker.passo() is False

    async with fabbrica() as session:
        riga = (
            await session.execute(
                text("SELECT stato, tentativi FROM job WHERE id = :id"), {"id": altro}
            )
        ).one()
    assert tuple(riga) == ("pending", 0)


async def test_un_eccezione_in_un_job_non_ferma_il_ciclo_e_la_cancellazione_lo_termina(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    primo = await accoda(fabbrica, user_id=UID, tipo="prova", payload=None)
    secondo = await accoda(fabbrica, user_id=UID, tipo="prova", payload=None)
    eseguiti: list[uuid.UUID] = []
    secondo_eseguito = asyncio.Event()

    async def esecutore(job: JobPreso) -> None:
        eseguiti.append(job.id)
        if job.id == primo:
            raise RuntimeError("guasto nel Job")
        secondo_eseguito.set()

    worker = Worker(
        session_factory=fabbrica, esecutori={"prova": esecutore}, orologio=lambda: ADESSO
    )
    ciclo = asyncio.create_task(worker.esegui())

    await asyncio.wait_for(secondo_eseguito.wait(), timeout=10)
    assert eseguiti == [primo, secondo]
    assert not ciclo.done()

    ciclo.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ciclo
