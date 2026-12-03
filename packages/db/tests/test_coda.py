"""Regole della coda senza database: dove va un `Job` interrotto e quanto aspetta."""

from datetime import timedelta

import pytest
from spesometro_core import StatoJob
from spesometro_db.coda import (
    TENTATIVI_MASSIMI,
    attesa_prima_del_nuovo_tentativo,
    stato_dopo_interruzione,
)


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
