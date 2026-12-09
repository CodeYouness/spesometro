"""Fascia «Account demo» (ticket 04 di account-demo, ADR 0028): solo per l'account demo,
su ogni pagina autenticata, mai sul login. Senza Docker: le pagine col database giù bastano."""

import uuid
from collections.abc import Iterator

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_web.demo import TESTO_FASCIA

# Lo stesso UID con cui `accedi_finto` fa entrare (`nicegui_main.py`).
UID = uuid.UUID("11111111-2222-3333-4444-555555555555")


@pytest.fixture
def account_demo() -> Iterator[None]:
    nicegui_app.state.demo_user_id_di_test = UID
    yield
    del nicegui_app.state.demo_user_id_di_test


@pytest.fixture
def altro_account_demo() -> Iterator[None]:
    nicegui_app.state.demo_user_id_di_test = uuid.uuid4()
    yield
    del nicegui_app.state.demo_user_id_di_test


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


@pytest.mark.usefixtures("account_demo")
# Le pagine che leggono il database prima di disegnarsi stanno nei test `integration`: qui
# bastano home e `/lista`, che col database giù si disegnano lo stesso.
@pytest.mark.parametrize("percorso", ["/", "/lista"])
async def test_l_account_demo_vede_la_fascia(user: User, percorso: str) -> None:
    await _entra(user)

    await user.open(percorso)

    await user.should_see(marker="fascia-demo")
    await user.should_see(TESTO_FASCIA)


@pytest.mark.usefixtures("account_demo")
async def test_il_login_non_mostra_la_fascia(user: User) -> None:
    await user.open("/login")

    await user.should_see(marker="accedi")
    await user.should_not_see(marker="fascia-demo")


@pytest.mark.usefixtures("altro_account_demo")
async def test_un_altro_utente_non_vede_la_fascia(user: User) -> None:
    await _entra(user)

    await user.open("/lista")

    await user.should_not_see(marker="fascia-demo")


async def test_senza_account_demo_nessuna_fascia(user: User) -> None:
    await _entra(user)

    await user.should_not_see(marker="fascia-demo")


@pytest.mark.usefixtures("account_demo")
async def test_col_database_giu_la_fascia_resta_senza_conteggio(user: User) -> None:
    await _entra(user)

    await user.open("/lista")

    await user.should_see(TESTO_FASCIA)
    await user.should_not_see("lavori oggi")


def test_il_conteggio_dice_i_lavori_sulla_quota() -> None:
    from spesometro_web.demo import testo_lavori

    assert testo_lavori(7) == "7/30 lavori oggi"
