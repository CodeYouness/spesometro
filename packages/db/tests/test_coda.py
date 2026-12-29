"""Regole della coda senza database: dove va un `Job` interrotto e quanto aspetta."""

import asyncio
from datetime import timedelta

import pytest
from spesometro_core import StatoJob
from spesometro_db import coda
from spesometro_db.coda import (
    TENTATIVI_MASSIMI,
    attesa_prima_del_nuovo_tentativo,
    con_secondo_tentativo,
    stato_dopo_interruzione,
)
from sqlalchemy import exc as sqlalchemy_exc


def test_tentativi_massimi_sono_tre() -> None:
    assert TENTATIVI_MASSIMI == 3


@pytest.mark.parametrize("tentativi_fatti", [0, 1, 2])
def test_con_tentativi_residui_torna_in_coda(tentativi_fatti: int) -> None:
    assert stato_dopo_interruzione(tentativi_fatti) is StatoJob.PENDING


@pytest.mark.parametrize("tentativi_fatti", [3, 4])
def test_a_tentativi_esauriti_fallisce(tentativi_fatti: int) -> None:
    assert stato_dopo_interruzione(tentativi_fatti) is StatoJob.FAILED


@pytest.mark.parametrize(("tentativi_fatti", "secondi"), [(1, 30), (2, 60), (3, 90)])
def test_l_attesa_prima_del_nuovo_tentativo_cresce_coi_tentativi(
    tentativi_fatti: int, secondi: int
) -> None:
    assert attesa_prima_del_nuovo_tentativo(tentativi_fatti) == timedelta(seconds=secondi)


# --- Secondo tentativo delle scritture (S5-13) ------------------------------------------------


class _Scrittura:
    """Un'operazione che solleva gli errori dati, uno per volta, poi riesce."""

    def __init__(self, *errori: BaseException) -> None:
        self._errori = list(errori)
        self.volte = 0

    async def __call__(self) -> str:
        self.volte += 1
        if self._errori:
            raise self._errori.pop(0)
        return "scritto"


def _caduta() -> sqlalchemy_exc.OperationalError:
    return sqlalchemy_exc.OperationalError("UPDATE job", {}, Exception("connessione caduta"))


@pytest.fixture(autouse=True)
def _senza_attesa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coda, "ATTESA_SECONDO_TENTATIVO_S", 0)


@pytest.mark.parametrize(
    "errore",
    [
        _caduta(),
        sqlalchemy_exc.InterfaceError("UPDATE job", {}, Exception()),
        sqlalchemy_exc.TimeoutError("pool"),
        sqlalchemy_exc.DBAPIError("UPDATE job", {}, Exception(), connection_invalidated=True),
        ConnectionRefusedError(),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_una_scrittura_si_ripete_una_volta_se_cade_la_connessione(errore: Exception) -> None:
    scrittura = _Scrittura(errore)

    assert await con_secondo_tentativo(scrittura) == "scritto"
    assert scrittura.volte == 2


async def test_al_secondo_errore_di_connessione_l_errore_sale() -> None:
    scrittura = _Scrittura(_caduta(), _caduta())

    with pytest.raises(sqlalchemy_exc.OperationalError):
        await con_secondo_tentativo(scrittura)
    assert scrittura.volte == 2


@pytest.mark.parametrize(
    "errore",
    [
        sqlalchemy_exc.IntegrityError("INSERT", {}, Exception()),
        LookupError("Job inesistente"),
        asyncio.CancelledError(),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_ogni_altro_errore_sale_subito(errore: BaseException) -> None:
    scrittura = _Scrittura(errore)

    with pytest.raises(type(errore)):
        await con_secondo_tentativo(scrittura)
    assert scrittura.volte == 1
