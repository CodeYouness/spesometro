"""Riga «modello · tempo · costo» (rifiniture 05): testo dai dati del `Job` o del messaggio."""

from decimal import Decimal

import pytest
from spesometro_web import consumo_modello as cm


@pytest.mark.parametrize(
    ("modello", "durata", "costo", "atteso"),
    [
        ("claude-haiku-5-5", 4.23, Decimal("0.0031"), "claude-haiku-5-5 · 4,2 s · 0,003 USD"),
        ("claude-haiku-5-5", 72.0, Decimal("0.0421"), "claude-haiku-5-5 · 1 min 12 s · 0,042 USD"),
        ("mistral-small", None, Decimal("0.0004"), "mistral-small · meno di 0,001 USD"),
        ("mistral-small", 0.04, Decimal("0"), "mistral-small · 0,0 s · 0,000 USD"),
        ("m", 1.0, None, "m · 1,0 s"),
        ("m", 1.0, Decimal("1.5"), "m · 1,0 s · 1,50 USD"),
        (None, 1.0, Decimal("0.01"), None),
        ("", 1.0, Decimal("0.01"), None),
    ],
)
def test_testo_consumo(
    modello: str | None, durata: float | None, costo: Decimal | None, atteso: str | None
) -> None:
    assert cm.testo_consumo(modello, durata, costo) == atteso


def test_dal_risultato_del_job() -> None:
    risultato = {"modello": "m", "durata_s": 2.5, "costo_usd": "0.002", "altro": 1}

    assert cm.consumo_da_risultato(risultato) == ("m", 2.5, Decimal("0.002"))


@pytest.mark.parametrize(
    "risultato",
    [None, {}, {"modello": "m", "costo_usd": "n/d", "durata_s": "x"}],
)
def test_dal_risultato_incompleto(risultato: dict | None) -> None:
    modello, durata, costo = cm.consumo_da_risultato(risultato)

    assert durata is None and costo is None
