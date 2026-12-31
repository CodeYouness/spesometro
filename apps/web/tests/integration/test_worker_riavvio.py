"""Worker e riavvii (rifiniture 04): il `Job` in corso torna in coda alla cancellazione; all'avvio
i `running` rimasti tornano `pending` dopo 180 s; la priorità di `crea_worker` vale nel worker."""

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime

from spesometro_db.coda import RITARDO_RIPRESA_ALL_AVVIO, accoda, prendi_prossimo
from spesometro_web.salvataggio import PRIORITA_JOB
from spesometro_web.salvataggio.worker import Worker
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py

ADESSO = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


async def _stato(fabbrica: Fabbrica, job_id: uuid.UUID):
    async with fabbrica() as session:
        return (
            (
                await session.execute(
                    text("SELECT stato, tentativi, lease_scade_il FROM job WHERE id = :id"),
                    {"id": job_id},
                )
            )
            .mappings()
            .one()
        )


async def _fino_a(condizione, *, entro_s: float = 5.0) -> None:
    async with asyncio.timeout(entro_s):
        while not await condizione():  # noqa: ASYNC110 (si interroga il database)
            await asyncio.sleep(0.02)


async def test_alla_cancellazione_il_job_in_corso_torna_pending(
    _dipendenze_di_test: None, fabbrica: Fabbrica
) -> None:
    iniziato = asyncio.Event()

    async def lento(job) -> None:
        iniziato.set()
        await asyncio.sleep(3600)

    job_id = await accoda(fabbrica, user_id=UID, tipo="estrazione_scontrino", payload=None)
    worker = Worker(
        session_factory=fabbrica,
        esecutori={"estrazione_scontrino": lento},
        orologio=lambda: ADESSO,
        intervallo_s=0.01,
    )
    compito = asyncio.create_task(worker.esegui())
    async with asyncio.timeout(5):
        await iniziato.wait()
    assert (await _stato(fabbrica, job_id))["stato"] == "running"

    compito.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await compito

    riga = await _stato(fabbrica, job_id)
    assert riga["stato"] == "pending"
    assert riga["tentativi"] == 1
    assert riga["lease_scade_il"] is None


async def test_all_avvio_gli_orfani_tornano_in_coda_dopo_90_secondi(
    _dipendenze_di_test: None, fabbrica: Fabbrica
) -> None:
    eseguiti: list[uuid.UUID] = []

    async def esegui(job) -> None:
        eseguiti.append(job.id)

    job_id = await accoda(fabbrica, user_id=UID, tipo="estrazione_scontrino", payload=None)
    await prendi_prossimo(fabbrica, ["estrazione_scontrino"], adesso=ADESSO)
    worker = Worker(
        session_factory=fabbrica,
        esecutori={"estrazione_scontrino": esegui},
        orologio=lambda: ADESSO,
        intervallo_s=0.01,
    )
    compito = asyncio.create_task(worker.esegui())

    async def rimesso() -> bool:
        return (await _stato(fabbrica, job_id))["stato"] == "pending"

    try:
        await _fino_a(rimesso)
        await asyncio.sleep(0.1)
    finally:
        compito.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await compito

    riga = await _stato(fabbrica, job_id)
    assert riga["lease_scade_il"] == ADESSO + RITARDO_RIPRESA_ALL_AVVIO
    assert riga["tentativi"] == 1
    assert eseguiti == []


async def test_il_worker_prende_prima_lo_scontrino_del_volantino_in_coda(
    _dipendenze_di_test: None, fabbrica: Fabbrica
) -> None:
    ordine: list[str] = []

    async def registra(job) -> None:
        ordine.append(job.tipo)

    pagina = await accoda(fabbrica, user_id=UID, tipo="estrazione_pagina_volantino", payload=None)
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET creato_il = now() - interval '1 hour' WHERE id = :id"),
            {"id": pagina},
        )
    await accoda(fabbrica, user_id=UID, tipo="estrazione_scontrino", payload=None)
    worker = Worker(
        session_factory=fabbrica,
        esecutori={t: registra for t in ("estrazione_scontrino", "estrazione_pagina_volantino")},
        orologio=lambda: ADESSO,
        priorita=PRIORITA_JOB,
    )

    assert await worker.passo()
    assert await worker.passo()

    assert ordine == ["estrazione_scontrino", "estrazione_pagina_volantino"]


async def test_il_job_eseguito_dal_worker_ha_la_durata_nel_risultato(
    _dipendenze_di_test: None, fabbrica: Fabbrica
) -> None:
    from spesometro_db.coda import completa

    async def esegui(job) -> None:
        await asyncio.sleep(0.15)
        await completa(fabbrica, job.id, {"modello": "finto"})

    job_id = await accoda(fabbrica, user_id=UID, tipo="estrazione_scontrino", payload=None)
    worker = Worker(
        session_factory=fabbrica,
        esecutori={"estrazione_scontrino": esegui},
        orologio=lambda: ADESSO,
    )

    assert await worker.passo()

    async with fabbrica() as session:
        risultato = await session.scalar(
            text("SELECT risultato FROM job WHERE id = :id"), {"id": job_id}
        )
    assert risultato["modello"] == "finto"
    assert 0.1 <= risultato["durata_s"] < 5
