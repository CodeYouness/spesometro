"""`/collega` e `/collegamenti` nel browser simulato (ADR 0038)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from mcp.server.auth.provider import AuthorizationParams
from nicegui import app as nicegui_app
from nicegui import ui
from nicegui.testing import User
from pydantic import AnyUrl
from spesometro_db.connettore import collegamenti_dell_utente, crea_collegamento, registra_client
from spesometro_web.connettore import Connettore, testi
from spesometro_web.connettore.indirizzi import indirizzo_connettore

from .aiuti_volantini import entra
from .conftest import UID, Fabbrica

RITORNO = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
async def connettore(fabbrica: Fabbrica) -> AsyncIterator[Connettore]:
    nuovo = Connettore(
        session_factory=fabbrica,
        indirizzo=indirizzo_connettore("https://spesometro.example"),
        segreto="s",
        orologio=lambda: datetime.now(UTC),
        caricamento_acceso=True,
    )
    await registra_client(fabbrica, client_id="c", nome="Claude", redirect_uris=[RITORNO])
    nicegui_app.state.connettore_di_test = nuovo
    yield nuovo
    del nicegui_app.state.connettore_di_test


@pytest.fixture
def user(connettore: Connettore, user: User) -> User:
    return user


async def _richiesta(connettore: Connettore, ritorno: str = RITORNO) -> str:
    client = await connettore.accesso.get_client("c")
    assert client is not None
    indirizzo = await connettore.accesso.authorize(
        client,
        AuthorizationParams(
            state="s",
            scopes=None,
            code_challenge="x" * 43,
            redirect_uri=AnyUrl(ritorno),
            redirect_uri_provided_explicitly=True,
        ),
    )
    return indirizzo.removeprefix("https://spesometro.example")


async def test_consenso_dice_chi_cosa_e_dove_e_porta_il_codice(
    connettore: Connettore, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    andati: list[str] = []
    await entra(user)
    monkeypatch.setattr(type(ui.navigate), "to", lambda self, dove, **_: andati.append(dove))
    pagina = await _richiesta(connettore)
    await user.open(pagina)
    await user.should_see("a@b.it")
    await user.should_see("«Claude»")
    await user.should_see("claude.ai")
    await user.should_see(testi.AVVISO_TUO)
    await user.should_not_see(marker="consenso-locale")
    user.find(marker="autorizza").click()
    await user.should_see(marker="consenso")
    assert len(andati) == 1 and andati[0].startswith(f"{RITORNO}?code=")
    await user.open(pagina)
    await user.should_see(testi.RICHIESTA_SCADUTA)


async def test_consenso_verso_questo_computer_avvisa(connettore: Connettore, user: User) -> None:
    await entra(user)
    await user.open(await _richiesta(connettore, "http://localhost:5000/callback"))
    await user.should_see(marker="consenso-locale")


async def test_il_consenso_non_sta_in_un_frame(connettore: Connettore, user: User) -> None:
    await entra(user)
    risposta = await user.http_client.get("/collega")
    assert risposta.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in risposta.headers["content-security-policy"]


async def test_elenco_e_scollega(connettore: Connettore, user: User, fabbrica: Fabbrica) -> None:
    await entra(user)
    await user.open("/collegamenti")
    await user.should_see(marker="link-collegamenti")
    await user.should_see("https://spesometro.example/mcp")
    await user.should_see(marker="nessun-collegamento")
    await crea_collegamento(
        fabbrica, user_id=UID, client_id="c", risorsa="r", adesso=datetime.now(UTC)
    )
    await user.open("/collegamenti")
    await user.should_see("mai usato")
    user.find(marker="scollega").click()
    await user.should_see(marker="nessun-collegamento")
    assert await collegamenti_dell_utente(fabbrica, user_id=UID) == []


async def test_la_demo_non_si_collega(
    connettore: Connettore, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from spesometro_web.connettore import pagine

    monkeypatch.setattr(pagine, "e_account_demo", lambda user_id: user_id == UID)
    await entra(user)
    await user.open(await _richiesta(connettore))
    await user.should_see(testi.DEMO_ESCLUSA)
    await user.should_not_see(marker="autorizza")
    await user.open("/collegamenti")
    await user.should_see(testi.DEMO_ESCLUSA)
