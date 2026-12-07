"""Il `Job` `ricalcolo_magazzino` (ticket 04 di magazzino-completo): l'esecutore ricalcola e
completa nella stessa transazione, e il worker dell'app lo pianifica dopo le 3 ora italiana.

Postgres usa e getta, Storage finto, `ProviderFinto` senza risposte (nessun modello chiamato).
Gli aiuti di `packages/db` (`dati_magazzino`) non si importano (vedi
`test_ricalcolo_magazzino.py`): gruppo, prodotto e scontrino si inseriscono qui.
"""

import asyncio
import importlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from spesometro_core.provider.finto import ProviderFinto
from spesometro_db import crea_profilo, prendi_prossimo
from spesometro_db.magazzino import TIPO_RICALCOLO_MAGAZZINO, accoda_ricalcolo
from spesometro_db.models import (
    InventoryItem,
    Job,
    Product,
    ProductGroup,
    Receipt,
    ReceiptLine,
)
from spesometro_web.ricalcolo_notturno import esegui_ricalcolo_magazzino
from spesometro_web.salvataggio import crea_worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

# 6/12/2026 alle 10 in Italia; l'acquisto del latte (durata tipica 7 giorni) è del 20/11.
ADESSO = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
PRIMA_DELLE_3 = datetime(2026, 12, 6, 1, 0, tzinfo=UTC)  # le 2 in Italia


async def _utente_col_latte(fabbrica: Fabbrica) -> tuple[uuid.UUID, uuid.UUID]:
    """Un utente nuovo con un acquisto di latte del 20/11: al 6/12 probabilmente finito."""
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    async with fabbrica() as session, session.begin():
        group_id = await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome="latte",
                categoria="latte e panna",
                unita_base="L",
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
            .returning(ProductGroup.id)
        )
        product_id = await session.scalar(
            insert(Product)
            .values(
                user_id=user_id,
                nome="Latte UHT 1 L",
                group_id=group_id,
                unita_di_vendita="pezzo",
                dimensione_base=Decimal("1"),
                unita_base="L",
                fonte="scontrino",
                stato="auto",
                confidenza=Decimal("0.900"),
            )
            .returning(Product.id)
        )
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 20, 9, 0),  # ora italiana, senza fuso
                totale=Decimal("1.00"),
            )
            .returning(Receipt.id)
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo="LATTE UHT",
                quantita=Decimal("1"),
                prezzo=Decimal("1.00"),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )
    return user_id, group_id


async def _voce(fabbrica: Fabbrica, user_id: uuid.UUID) -> InventoryItem | None:
    async with fabbrica() as session:
        return await session.scalar(select(InventoryItem).where(InventoryItem.user_id == user_id))


async def _job(fabbrica: Fabbrica, job_id: uuid.UUID) -> Job:
    async with fabbrica() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        return job


async def _accoda(fabbrica: Fabbrica, user_id: uuid.UUID, giorno: date) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await accoda_ricalcolo(session, user_id=user_id, giorno=giorno)


async def test_l_esecutore_ricalcola_e_completa(fabbrica: Fabbrica) -> None:
    io, latte = await _utente_col_latte(fabbrica)
    # Il giorno del payload è vecchio: si ricalcola comunque a oggi (6/12).
    job_id = await _accoda(fabbrica, io, date(2026, 12, 1))
    job = await prendi_prossimo(fabbrica, [TIPO_RICALCOLO_MAGAZZINO], adesso=ADESSO)
    assert job is not None and job.id == job_id

    await esegui_ricalcolo_magazzino(job, session_factory=fabbrica, orologio=lambda: ADESSO)

    voce = await _voce(fabbrica, io)
    assert voce is not None
    assert (voce.group_id, voce.data_ultimo_acquisto, voce.probabilmente_finito) == (
        latte,
        date(2026, 11, 20),
        True,
    )
    chiuso = await _job(fabbrica, job_id)
    assert (chiuso.stato, chiuso.risultato, chiuso.lease_scade_il) == (
        "done",
        {"giorno": "2026-12-06"},
        None,
    )


async def test_un_job_non_piu_running_non_scrive_nulla(fabbrica: Fabbrica) -> None:
    io, _ = await _utente_col_latte(fabbrica)
    job_id = await _accoda(fabbrica, io, date(2026, 12, 6))
    job = await prendi_prossimo(fabbrica, [TIPO_RICALCOLO_MAGAZZINO], adesso=ADESSO)
    assert job is not None and job.id == job_id
    # Lease scaduto e `Job` rimesso in coda da un altro giro.
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job_id).values(stato="pending"))

    await esegui_ricalcolo_magazzino(job, session_factory=fabbrica, orologio=lambda: ADESSO)

    assert await _voce(fabbrica, io) is None
    assert (await _job(fabbrica, job_id)).stato == "pending"


async def test_un_errore_non_passeggero_fallisce_subito(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    io, _ = await _utente_col_latte(fabbrica)
    job_id = await _accoda(fabbrica, io, date(2026, 12, 6))
    job = await prendi_prossimo(fabbrica, [TIPO_RICALCOLO_MAGAZZINO], adesso=ADESSO)
    assert job is not None

    async def rotto(*args: object, **kwargs: object) -> None:
        raise ValueError("dati dello scontrino")

    # Il modulo dal `sys.modules` di adesso: altri test possono averlo ricaricato.
    modulo = importlib.import_module("spesometro_web.ricalcolo_notturno")
    monkeypatch.setattr(modulo, "ricalcola_magazzino", rotto)
    await modulo.esegui_ricalcolo_magazzino(job, session_factory=fabbrica, orologio=lambda: ADESSO)

    chiuso = await _job(fabbrica, job_id)
    assert (chiuso.stato, chiuso.errore) == ("failed", "ValueError")


async def test_un_errore_passeggero_rimette_in_coda(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    io, _ = await _utente_col_latte(fabbrica)
    job_id = await _accoda(fabbrica, io, date(2026, 12, 6))
    job = await prendi_prossimo(fabbrica, [TIPO_RICALCOLO_MAGAZZINO], adesso=ADESSO)
    assert job is not None

    async def lento(*args: object, **kwargs: object) -> None:
        raise TimeoutError

    # Il modulo dal `sys.modules` di adesso: altri test possono averlo ricaricato.
    modulo = importlib.import_module("spesometro_web.ricalcolo_notturno")
    monkeypatch.setattr(modulo, "ricalcola_magazzino", lento)
    await modulo.esegui_ricalcolo_magazzino(job, session_factory=fabbrica, orologio=lambda: ADESSO)

    assert (await _job(fabbrica, job_id)).stato == "pending"


async def _gira(fabbrica: Fabbrica, adesso: datetime, finche: object, volte: int = 100) -> None:
    worker = crea_worker(
        session_factory=fabbrica,
        storage=StorageFinto(),
        provider=ProviderFinto([]),
        orologio=lambda: adesso,
    )
    ciclo = asyncio.create_task(worker.esegui())
    try:
        for _ in range(volte):
            if await finche():  # type: ignore[operator]
                break
            await asyncio.sleep(0.05)
    finally:
        ciclo.cancel()
        with pytest.raises(asyncio.CancelledError):
            await ciclo


async def _ricalcoli(fabbrica: Fabbrica, user_id: uuid.UUID) -> list[tuple[str, str]]:
    async with fabbrica() as session:
        righe = await session.execute(
            select(Job.payload, Job.stato).where(
                Job.user_id == user_id, Job.tipo == TIPO_RICALCOLO_MAGAZZINO
            )
        )
        return [(p["giorno"], s) for p, s in righe]


async def test_il_worker_dell_app_pianifica_ed_esegue_il_notturno(fabbrica: Fabbrica) -> None:
    """Avvio alle 10 (l'app era spenta alle 3): il worker recupera, accoda un `Job` per
    l'utente e lo esegue; un secondo worker (un riavvio) non accoda doppioni."""
    io, _ = await _utente_col_latte(fabbrica)

    async def fatto() -> bool:
        return await _ricalcoli(fabbrica, io) == [("2026-12-06", "done")]

    await _gira(fabbrica, ADESSO, fatto)
    assert await fatto()
    voce = await _voce(fabbrica, io)
    assert voce is not None and voce.probabilmente_finito

    # Il riavvio: nessun nuovo `Job` per il giorno.
    await _gira(fabbrica, ADESSO, fatto, volte=4)
    assert await _ricalcoli(fabbrica, io) == [("2026-12-06", "done")]


async def test_prima_delle_3_il_worker_non_pianifica(fabbrica: Fabbrica) -> None:
    io, _ = await _utente_col_latte(fabbrica)

    async def mai() -> bool:
        return False

    await _gira(fabbrica, PRIMA_DELLE_3, mai, volte=4)

    assert await _ricalcoli(fabbrica, io) == []
