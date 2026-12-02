"""Regola della coda senza database: dove va un `Job` interrotto dati i tentativi fatti."""

import pytest
from spesometro_core import StatoJob
from spesometro_db.coda import TENTATIVI_MASSIMI, stato_dopo_interruzione


def test_tentativi_massimi_sono_tre() -> None:
    assert TENTATIVI_MASSIMI == 3


@pytest.mark.parametrize("tentativi_fatti", [0, 1, 2])
def test_con_tentativi_residui_torna_in_coda(tentativi_fatti: int) -> None:
    assert stato_dopo_interruzione(tentativi_fatti) is StatoJob.PENDING


@pytest.mark.parametrize("tentativi_fatti", [3, 4])
def test_a_tentativi_esauriti_fallisce(tentativi_fatti: int) -> None:
    assert stato_dopo_interruzione(tentativi_fatti) is StatoJob.FAILED
