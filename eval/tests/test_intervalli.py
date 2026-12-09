"""Intervalli di confidenza dell'eval (rifiniture 13): Wilson e bootstrap per scontrino."""

import pytest
from spesometro_eval.intervalli import bootstrap, wilson


def test_wilson_su_valori_noti() -> None:
    # 50 su 50: il limite superiore resta 100%, quello inferiore ~92,9%.
    basso, alto = wilson(50, 50)
    assert basso == pytest.approx(0.9287, abs=1e-4)
    assert alto == 1.0
    basso, alto = wilson(5, 10)
    assert (basso, alto) == (pytest.approx(0.2366, abs=1e-4), pytest.approx(0.7634, abs=1e-4))
    basso, alto = wilson(0, 7)
    assert basso == 0.0 and alto == pytest.approx(0.3543, abs=1e-4)


def test_wilson_senza_osservazioni_non_ha_intervallo() -> None:
    assert wilson(0, 0) is None


def test_bootstrap_ricampiona_le_unita_ed_e_riproducibile() -> None:
    unita = [0.0, 0.0, 1.0, 1.0]

    def media(campione: list[float]) -> float:
        return sum(campione) / len(campione)

    primo = bootstrap(unita, media, ripetizioni=2000, seme=7)
    assert primo == bootstrap(unita, media, ripetizioni=2000, seme=7)
    assert primo is not None
    basso, alto = primo
    assert 0.0 <= basso < 0.5 < alto <= 1.0


def test_bootstrap_costante_e_vuoto() -> None:
    assert bootstrap([3.0, 3.0], lambda c: c[0], ripetizioni=50) == (3.0, 3.0)
    assert bootstrap([], lambda c: 0.0) is None


def test_bootstrap_salta_i_campioni_senza_valore() -> None:
    # Una metrica non definita su un campione (None) non entra nei percentili.
    assert bootstrap([1.0, 2.0], lambda c: None if 2.0 not in c else 2.0, ripetizioni=200) == (
        2.0,
        2.0,
    )
