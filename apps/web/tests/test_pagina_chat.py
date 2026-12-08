"""Pagina `/chat` senza Docker (ticket 06 della chat): login, «Chat non configurata», database
giù, link dalla home e testi. Il flusso con le risposte sta nei test `integration`."""

from collections.abc import Iterator
from typing import Any

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_core.provider.finto import IncorporatoreFinto, ProviderChatFinto
from spesometro_web.chat import testi
from sqlalchemy.exc import OperationalError

PERCORSO = "/chat"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


@pytest.fixture
def chat_finta() -> Iterator[ProviderChatFinto]:
    provider = ProviderChatFinto([])
    nicegui_app.state.chat_di_test = (provider, IncorporatoreFinto())
    yield provider
    del nicegui_app.state.chat_di_test


async def test_senza_sessione_la_pagina_rimanda_al_login(user: User) -> None:
    await user.open(PERCORSO)

    await user.should_see(marker="accedi")


async def test_la_home_porta_alla_chat(user: User) -> None:
    await _entra(user)

    await user.should_see(marker="link-chat")
    user.find(marker="link-chat").click()

    await user.should_see(marker="chat-non-configurata")


async def test_senza_chiave_la_chat_non_e_configurata(user: User) -> None:
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(testi.TESTO_NON_CONFIGURATA)
    await user.should_not_see(marker="domanda")


async def test_col_database_giu_la_pagina_dice_di_riprovare(
    chat_finta: ProviderChatFinto,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def giu(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("SELECT chat_message", {}, OSError("domanda privata"))

    await _entra(user)
    monkeypatch.setattr("spesometro_web.chat.pagina.messaggi_aperti", giu)

    await user.open(PERCORSO)

    await user.should_see(marker="chat-non-disponibile")
    await user.should_not_see(marker="domanda")
    assert "OperationalError" in caplog.text
    assert "domanda privata" not in caplog.text
    assert chat_finta.chiamate == []


def test_riga_delle_fonti_salvate() -> None:
    assert testi.riga_delle_fonti(None) == "Fonti: nessun dato consultato"
    assert testi.riga_delle_fonti([{"tipo": "magazzino", "al": "2026-12-07"}]) == (
        "Fonti: magazzino stimato al 7/12"
    )


def test_tre_domande_di_esempio() -> None:
    assert len(testi.DOMANDE_DI_ESEMPIO) == 3
