"""Pulizie: bozze scadute e originali rimasti (ticket 15).

Postgres usa e getta, Storage finto, orologio finto: `creato_il` e lo stato dei `Job` si
impostano nel test, poi si guarda cosa c'è nel database e nello Storage dopo una passata.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto
from spesometro_db import JobPreso, accoda, crea_profilo
from spesometro_db.models import Job
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.salvataggio.pulizie import esegui_pulizie
from spesometro_web.salvataggio.worker import Esecutore, Pulizie, Worker
from spesometro_web.storage import ErroreStorage, StorageFinto
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ADESSO = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"

type Fabbrica = async_sessionmaker[AsyncSession]


def _bozza(esito: str) -> dict[str, Any]:
    return {"estrazione_grezza": {}, "modello": "finto", "esito": esito}


async def _job(
    fabbrica: Fabbrica,
    storage: StorageFinto,
    *,
    stato: str,
    risultato: dict[str, Any] | None = None,
    eta: timedelta = timedelta(hours=1),
) -> uuid.UUID:
    """Un `Job` di estrazione con l'originale nello Storage, nato `eta` prima di `ADESSO`."""
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "semplice.png").read_bytes() + uuid.uuid4().bytes,
        content_type="image/png",
    )
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(stato=stato, risultato=risultato, creato_il=ADESSO - eta)
        )
    return job_id


async def _esito(fabbrica: Fabbrica, job_id: uuid.UUID) -> str | None:
    async with fabbrica() as session:
        risultato = await session.scalar(select(Job.risultato).where(Job.id == job_id))
    return (risultato or {}).get("esito")


def _originale(job_id: uuid.UUID) -> str:
    return f"{UID}/{job_id}"


async def test_una_bozza_di_7_giorni_e_un_minuto_scade_e_perde_l_originale(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    vecchia = await _job(
        fabbrica,
        storage,
        stato="done",
        risultato=_bozza("da_confermare"),
        eta=timedelta(days=7, minutes=1),
    )
    recente = await _job(
        fabbrica, storage, stato="done", risultato=_bozza("da_confermare"), eta=timedelta(days=6)
    )

    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)

    assert await _esito(fabbrica, vecchia) == "scaduta"
    assert _originale(vecchia) not in storage.oggetti
    assert await _esito(fabbrica, recente) == "da_confermare"
    assert _originale(recente) in storage.oggetti


async def test_gli_originali_rimasti_dei_job_chiusi_vengono_eliminati(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    chiusi = [
        await _job(fabbrica, storage, stato="done", risultato=_bozza("confermata")),
        await _job(fabbrica, storage, stato="done", risultato=_bozza("scartata")),
        await _job(fabbrica, storage, stato="done", risultato=_bozza("duplicata")),
        await _job(fabbrica, storage, stato="failed"),
    ]

    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)

    assert storage.oggetti == {}
    for job_id in chiusi:
        assert _originale(job_id) not in storage.oggetti


async def test_gli_originali_delle_bozze_aperte_restano(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    aperti = [
        await _job(fabbrica, storage, stato="pending", eta=timedelta(days=30)),
        await _job(fabbrica, storage, stato="running", eta=timedelta(days=30)),
        await _job(fabbrica, storage, stato="done", risultato=_bozza("da_confermare")),
    ]
    prima = dict(storage.oggetti)

    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)

    assert storage.oggetti == prima
    assert set(storage.oggetti) == {_originale(job_id) for job_id in aperti}


async def test_una_passata_ripetuta_non_da_errori(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    scaduta = await _job(
        fabbrica, storage, stato="done", risultato=_bozza("da_confermare"), eta=timedelta(days=8)
    )
    # L'originale di un `Job` fallito già eliminato al fallimento: non c'è più.
    fallito = await _job(fabbrica, storage, stato="failed")
    del storage.oggetti[_originale(fallito)]

    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)
    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)

    assert await _esito(fabbrica, scaduta) == "scaduta"
    assert storage.oggetti == {}


async def test_un_errore_dello_storage_su_un_originale_non_ferma_gli_altri(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    guasto = await _job(fabbrica, storage, stato="failed")
    sano = await _job(fabbrica, storage, stato="failed")
    elimina = storage.elimina

    async def elimina_con_guasto(percorso: str) -> None:
        if percorso == _originale(guasto):
            raise ErroreStorage("Storage: elimina non riuscita (HTTP 503)")
        await elimina(percorso)

    storage.elimina = elimina_con_guasto  # type: ignore[method-assign]
    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)
    assert set(storage.oggetti) == {_originale(guasto)}

    # Alla passata dopo lo Storage risponde: l'originale rimasto va via.
    storage.elimina = elimina  # type: ignore[method-assign]
    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)
    assert storage.oggetti == {}
    assert _originale(sano) not in storage.oggetti


def _worker(
    fabbrica: Fabbrica, pulizie: Pulizie, esecutori: dict[str, Esecutore] | None = None
) -> Worker:
    return Worker(
        session_factory=fabbrica,
        esecutori=esecutori or {},
        orologio=lambda: ADESSO,
        pulizie=pulizie,
        intervallo_s=0.05,
    )


async def _ferma(ciclo: asyncio.Task[None]) -> None:
    ciclo.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ciclo


async def test_la_passata_parte_all_avvio_del_worker(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    scaduta = await _job(
        fabbrica, storage, stato="done", risultato=_bozza("da_confermare"), eta=timedelta(days=8)
    )
    worker = _worker(fabbrica, partial(esegui_pulizie, session_factory=fabbrica, storage=storage))

    ciclo = asyncio.create_task(worker.esegui())
    try:
        for _ in range(100):
            if await _esito(fabbrica, scaduta) == "scaduta" and not storage.oggetti:
                break
            await asyncio.sleep(0.05)
    finally:
        await _ferma(ciclo)

    assert await _esito(fabbrica, scaduta) == "scaduta"
    assert storage.oggetti == {}


async def test_il_worker_dell_app_fa_le_pulizie(fabbrica: Fabbrica, storage: StorageFinto) -> None:
    """`crea_worker` collega le pulizie: senza, in produzione non girerebbero mai."""
    scaduta = await _job(
        fabbrica, storage, stato="done", risultato=_bozza("da_confermare"), eta=timedelta(days=8)
    )
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        orologio=lambda: ADESSO,
    )

    ciclo = asyncio.create_task(worker.esegui())
    try:
        for _ in range(100):
            if await _esito(fabbrica, scaduta) == "scaduta" and not storage.oggetti:
                break
            await asyncio.sleep(0.05)
    finally:
        await _ferma(ciclo)

    assert await _esito(fabbrica, scaduta) == "scaduta"
    assert storage.oggetti == {}


async def test_un_errore_nella_passata_non_ferma_il_polling_della_coda(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    job_id = await accoda(fabbrica, user_id=UID, tipo="prova", payload=None)
    passate: list[datetime] = []
    eseguito = asyncio.Event()

    async def pulizie_guaste(*, adesso: datetime) -> None:
        passate.append(adesso)
        raise RuntimeError("guasto nella pulizia")

    async def esecutore(job: JobPreso) -> None:
        assert job.id == job_id
        eseguito.set()

    worker = _worker(fabbrica, pulizie_guaste, {"prova": esecutore})
    ciclo = asyncio.create_task(worker.esegui())
    try:
        await asyncio.wait_for(eseguito.wait(), timeout=10)
        await asyncio.sleep(0.2)  # qualche giro in più: con l'orologio fermo nessuna nuova passata
        assert not ciclo.done()
    finally:
        await _ferma(ciclo)

    assert passate == [ADESSO]


async def test_la_pagina_di_una_bozza_scaduta_mostra_il_messaggio_della_scadenza(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    scaduta = await _job(
        fabbrica, storage, stato="done", risultato=_bozza("da_confermare"), eta=timedelta(days=8)
    )
    await esegui_pulizie(session_factory=fabbrica, storage=storage, adesso=ADESSO)

    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)
    await user.open(f"/scontrini/job/{scaduta}")

    await user.should_see("Bozza scaduta: non è stata confermata entro 7 giorni.", retries=20)
