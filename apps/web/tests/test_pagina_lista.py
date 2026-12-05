"""Pagina `/lista` senza Docker (ticket 06 di lista-ottimizzata): login e database giù.

L'engine di `nicegui_main.py` punta a un database che non c'è: ogni lettura fallisce.
"""

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User

PERCORSO = "/lista"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def test_senza_sessione_la_pagina_rimanda_al_login(user: User) -> None:
    await user.open(PERCORSO)

    await user.should_see(marker="accedi")
    await user.should_not_see(marker="lista")
    await user.should_not_see(marker="prepara")


async def test_col_database_giu_la_pagina_dice_di_riprovare_senza_errore(
    user: User, caplog: pytest.LogCaptureFixture
) -> None:
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="lista-non-disponibile")
    await user.should_see("riprova tra poco")
    await user.should_see(marker="link-home")
    await user.should_not_see(marker="lista")
    await user.should_not_see(marker="approvata")


@pytest.fixture
def senza_checkpointer() -> object:
    nicegui_app.state.checkpointer_di_test = None
    yield
    del nicegui_app.state.checkpointer_di_test


async def test_senza_checkpointer_la_pagina_dice_non_disponibile(
    senza_checkpointer: None, user: User
) -> None:
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="lista-non-disponibile")
