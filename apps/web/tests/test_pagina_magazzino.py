"""Pagina `/magazzino` senza Docker (ticket 06 di magazzino-lista): login e database giù.

L'engine di `nicegui_main.py` non si connette mai; il database giù si simula sostituendo la
lettura della pagina con una che solleva l'errore del pooler che non risponde.
"""

import sys
from decimal import InvalidOperation
from typing import Any

import pytest
from nicegui.testing import User
from sqlalchemy.exc import OperationalError

PERCORSO = "/magazzino"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def test_senza_sessione_la_pagina_rimanda_al_login(user: User) -> None:
    await user.open(PERCORSO)

    await user.should_see(marker="accedi")
    await user.should_not_see(marker="magazzino")
    await user.should_not_see(marker="magazzino-vuoto")


@pytest.mark.parametrize(
    "errore",
    [
        OperationalError("SELECT inventory_item", {}, OSError("LATTE PS UHT 1L")),
        ConnectionRefusedError("LATTE PS UHT 1L"),
    ],
)
async def test_col_database_giu_la_pagina_dice_di_riprovare_senza_errore(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    errore: Exception,
) -> None:
    await _entra(user)

    async def database_giu(*args: Any, **kwargs: Any) -> list[object]:
        raise errore

    # Per nome: dopo ogni test NiceGUI toglie da `sys.modules` i moduli delle pagine, quindi
    # quello che serve la pagina di questo test non è quello importato all'inizio del file.
    monkeypatch.setattr("spesometro_web.magazzino.pagina_magazzino.voci_magazzino", database_giu)

    await user.open(PERCORSO)

    await user.should_see(marker="magazzino-non-disponibile")
    await user.should_see("riprova tra poco")
    await user.should_see(marker="link-home")
    await user.should_not_see(marker="magazzino")
    await user.should_not_see(marker="magazzino-vuoto")
    assert type(errore).__name__ in caplog.text
    assert "LATTE" not in caplog.text


@pytest.mark.parametrize(
    "errore",
    [
        InvalidOperation([InvalidOperation]),
        OverflowError("date value out of range"),
        ValueError("LATTE PS UHT 1L"),
    ],
)
async def test_un_errore_sui_dati_nel_calcolo_dice_non_disponibile(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    errore: Exception,
) -> None:
    # Revisione, minore b: il calcolo puro sta dentro la stessa protezione della lettura.
    await _entra(user)

    async def una_voce(*args: Any, **kwargs: Any) -> list[object]:
        return [object()]

    def calcolo_rotto(*args: Any, **kwargs: Any) -> list[object]:
        raise errore

    monkeypatch.setattr("spesometro_web.magazzino.pagina_magazzino.voci_magazzino", una_voce)
    # Il modulo dei testi è quello in `sys.modules` dopo l\'esecuzione del main file.
    monkeypatch.setattr(
        sys.modules["spesometro_web.magazzino.testi"], "voci_in_ordine", calcolo_rotto
    )

    await user.open(PERCORSO)

    await user.should_see(marker="magazzino-non-disponibile")
    await user.should_not_see(marker="magazzino")
    assert type(errore).__name__ in caplog.text
    assert "LATTE" not in caplog.text
