"""Home a matching finito (rifiniture 07): un timer rilegge finché c'è un abbinamento in corso,
poi si spegne; «Riprova» con il database giù dice di riprovare. Letture e riprova finte."""

import uuid
from collections.abc import Iterator
from datetime import datetime

import pytest
from nicegui import app as nicegui_app
from nicegui import ui
from nicegui.testing import User
from spesometro_web.matching.riprova import ScontrinoConRigheDaAbbinare, StatoMatchingHome
from spesometro_web.pagine import TESTO_RIPROVA_NON_RIUSCITA
from sqlalchemy.exc import OperationalError

RECEIPT = uuid.UUID(int=7)


def _stato(*, in_corso: bool, righe: int = 2) -> StatoMatchingHome:
    return StatoMatchingHome(
        elementi_in_revisione=0,
        scontrini=(
            ScontrinoConRigheDaAbbinare(
                receipt_id=RECEIPT,
                catena="lidl",
                data_ora=datetime(2026, 12, 8, 18, 5),
                righe_da_abbinare=righe,
                matching_in_corso=in_corso,
                ultimo_matching_fallito=False,
            ),
        )
        if righe
        else (),
    )


class _Letture:
    """Abbinamento in corso finché il test non dice `finito`."""

    def __init__(self, *, finito: bool = False) -> None:
        self.finito = finito

    async def __call__(self, user_id: uuid.UUID) -> StatoMatchingHome:
        if self.finito:
            return _stato(in_corso=False, righe=0)
        return _stato(in_corso=True)


class _SempreFermo:
    async def __call__(self, user_id: uuid.UUID) -> StatoMatchingHome:
        return _stato(in_corso=False)


@pytest.fixture
def letture() -> Iterator[_Letture]:
    finte = _Letture()
    nicegui_app.state.matching_home_di_test = finte
    yield finte
    del nicegui_app.state.matching_home_di_test


@pytest.fixture(
    params=[
        ConnectionRefusedError("database giù"),
        OperationalError("SELECT 1", {}, Exception("pooler giù")),
    ],
    ids=["oserror", "sqlalchemy"],
)
def riprova_rotta(request: pytest.FixtureRequest) -> Iterator[None]:
    async def rotta(user_id: uuid.UUID, receipt_id: uuid.UUID):
        raise request.param

    nicegui_app.state.matching_home_di_test = _SempreFermo()
    nicegui_app.state.riprova_matching_di_test = rotta
    yield
    del nicegui_app.state.matching_home_di_test
    del nicegui_app.state.riprova_matching_di_test


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def test_la_home_si_aggiorna_a_matching_finito_e_il_timer_si_spegne(
    letture: _Letture, user: User
) -> None:
    await _entra(user)
    await user.open("/")
    await user.should_see(marker=f"matching-in-corso-{RECEIPT}")

    letture.finito = True

    await user.should_see("Nessuna riga da abbinare", retries=60)
    await user.should_not_see(marker="matching-in-corso")
    timer = [
        t
        for t in user.find(ui.timer).elements
        if t.active and "ricontrollo-sessione" not in t._markers
    ]
    assert timer == []


async def test_riprova_col_database_giu_mostra_un_messaggio(
    riprova_rotta: None, user: User
) -> None:
    await _entra(user)
    await user.open("/")

    user.find(marker=f"riprova-{RECEIPT}").click()

    await user.should_see(TESTO_RIPROVA_NON_RIUSCITA)
