"""Pianificazione giornaliera del worker (ticket 04 di magazzino-completo): orologio finto, nessun
database (la `session_factory` finta solleva: il giro del worker fallisce e il ciclo continua)."""

import asyncio
from datetime import UTC, date, datetime
from typing import Any

import pytest
from spesometro_web.salvataggio.worker import Worker, giorno_da_pianificare

# 6/12/2026: in Italia UTC+1 (ora solare). Le 3:00 italiane sono le 2:00 UTC.
PRIMA_DELLE_3 = datetime(2026, 12, 6, 1, 59, tzinfo=UTC)  # 2:59 in Italia
ALLE_3 = datetime(2026, 12, 6, 2, 0, tzinfo=UTC)
ALLE_10 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
GIORNO_DOPO = datetime(2026, 12, 7, 2, 30, tzinfo=UTC)
# 23:30 UTC del 6/12 è già il 7/12 in Italia (0:30): prima delle 3, nulla.
MEZZANOTTE_E_MEZZA = datetime(2026, 12, 6, 23, 30, tzinfo=UTC)


class _Orologio:
    def __init__(self, adesso: datetime) -> None:
        self.adesso = adesso

    def __call__(self) -> datetime:
        return self.adesso


class _Pianificazione:
    def __init__(self, *, errori: int = 0) -> None:
        self.giorni: list[date] = []
        self._errori = errori

    async def __call__(self, *, giorno: date) -> None:
        self.giorni.append(giorno)
        if self._errori:
            self._errori -= 1
            raise RuntimeError("database giù")


def _fabbrica_rotta() -> Any:
    raise ConnectionError("nessun database nei test unitari")


def _worker(orologio: _Orologio, pianificazione: _Pianificazione) -> Worker:
    return Worker(
        session_factory=_fabbrica_rotta,  # type: ignore[arg-type]
        esecutori={},
        orologio=orologio,
        pianificazione=pianificazione,
        intervallo_s=0.001,
    )


@pytest.mark.parametrize(
    ("adesso", "ultimo", "atteso"),
    [
        (PRIMA_DELLE_3, None, None),
        (ALLE_3, None, date(2026, 12, 6)),
        (ALLE_10, date(2026, 12, 6), None),
        (ALLE_10, date(2026, 12, 5), date(2026, 12, 6)),
        (MEZZANOTTE_E_MEZZA, date(2026, 12, 6), None),
        (GIORNO_DOPO, date(2026, 12, 6), date(2026, 12, 7)),
        # Ora legale: le 3:00 italiane del 1/7 sono le 1:00 UTC.
        (datetime(2026, 7, 1, 0, 59, tzinfo=UTC), None, None),
        (datetime(2026, 7, 1, 1, 0, tzinfo=UTC), None, date(2026, 7, 1)),
    ],
)
def test_giorno_da_pianificare(adesso: datetime, ultimo: date | None, atteso: date | None) -> None:
    assert giorno_da_pianificare(ultimo=ultimo, adesso=adesso) == atteso


async def test_prima_delle_3_nessuna_pianificazione() -> None:
    pianificazione = _Pianificazione()
    worker = _worker(_Orologio(PRIMA_DELLE_3), pianificazione)

    assert not await worker._pianifica_se_tocca()
    assert pianificazione.giorni == []


async def test_una_volta_al_giorno_dopo_le_3() -> None:
    orologio = _Orologio(PRIMA_DELLE_3)
    pianificazione = _Pianificazione()
    worker = _worker(orologio, pianificazione)

    await worker._pianifica_se_tocca()
    orologio.adesso = ALLE_3
    assert await worker._pianifica_se_tocca()
    # Secondo giro, stesso giorno (anche più tardi): nulla.
    assert not await worker._pianifica_se_tocca()
    orologio.adesso = ALLE_10
    assert not await worker._pianifica_se_tocca()
    # Dopo la mezzanotte italiana ma prima delle 3: nulla.
    orologio.adesso = MEZZANOTTE_E_MEZZA
    assert not await worker._pianifica_se_tocca()
    # Il giorno dopo, alle 3 passate: di nuovo.
    orologio.adesso = GIORNO_DOPO
    assert await worker._pianifica_se_tocca()

    assert pianificazione.giorni == [date(2026, 12, 6), date(2026, 12, 7)]


async def test_un_worker_avviato_alle_10_recupera() -> None:
    pianificazione = _Pianificazione()
    worker = _worker(_Orologio(ALLE_10), pianificazione)

    assert await worker._pianifica_se_tocca()
    assert pianificazione.giorni == [date(2026, 12, 6)]


async def test_dopo_un_errore_si_riprova_al_giro_dopo() -> None:
    pianificazione = _Pianificazione(errori=1)
    worker = _worker(_Orologio(ALLE_10), pianificazione)

    assert not await worker._pianifica_se_tocca()
    assert await worker._pianifica_se_tocca()
    assert not await worker._pianifica_se_tocca()
    assert pianificazione.giorni == [date(2026, 12, 6), date(2026, 12, 6)]


async def test_un_errore_nella_pianificazione_non_ferma_il_ciclo() -> None:
    pianificazione = _Pianificazione(errori=3)
    worker = _worker(_Orologio(ALLE_10), pianificazione)

    ciclo = asyncio.create_task(worker.esegui())
    try:
        for _ in range(200):
            if len(pianificazione.giorni) >= 4:
                break
            await asyncio.sleep(0.005)
        # Tre errori, poi riuscita; il ciclo continua (il giro senza database fallisce anche lui).
        await asyncio.sleep(0.02)
        assert not ciclo.done()
    finally:
        ciclo.cancel()
        with pytest.raises(asyncio.CancelledError):
            await ciclo
    assert pianificazione.giorni == [date(2026, 12, 6)] * 4


async def test_la_cancellazione_della_pianificazione_sale() -> None:
    async def cancellata(*, giorno: date) -> None:
        raise asyncio.CancelledError

    worker = Worker(
        session_factory=_fabbrica_rotta,  # type: ignore[arg-type]
        esecutori={},
        orologio=_Orologio(ALLE_10),
        pianificazione=cancellata,
    )
    with pytest.raises(asyncio.CancelledError):
        await worker._pianifica_se_tocca()


async def test_col_database_giu_all_avvio_il_ciclo_parte_lo_stesso() -> None:
    pianificazione = _Pianificazione()
    worker = _worker(_Orologio(ALLE_10), pianificazione)

    compito = asyncio.create_task(worker.esegui())
    await asyncio.sleep(0.05)
    compito.cancel()
    with pytest.raises(asyncio.CancelledError):
        await compito

    assert pianificazione.giorni == [date(2026, 12, 6)]


def test_la_priorita_della_coda_mette_lo_scontrino_davanti_al_volantino() -> None:
    from spesometro_web.salvataggio import PRIORITA_JOB

    assert PRIORITA_JOB[:2] == ("estrazione_scontrino", "matching_scontrino")
    assert PRIORITA_JOB.index("preparazione_volantino") < PRIORITA_JOB.index(
        "estrazione_pagina_volantino"
    )
