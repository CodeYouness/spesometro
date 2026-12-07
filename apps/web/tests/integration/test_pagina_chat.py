"""Pagina `/chat` (ticket 06 della chat): utente di test di NiceGUI, Postgres usa e getta e
provider finto. Oggi è il 25/11/2026, dall'orologio fisso di `nicegui_main.py`."""

from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_core.chat import MESSAGGIO_ERRORE
from spesometro_core.provider.finto import (
    IncorporatoreFinto,
    ProviderChatFinto,
    risposta_testo,
    risposta_tool,
)
from spesometro_db.models import ChatMessage, Flyer, Offer
from sqlalchemy import func, insert, select

from apps.web.tests.integration.aiuti_volantini import ATTESA, UID, Fabbrica, entra

PERCORSO = "/chat"


@pytest.fixture
def provider() -> Iterator[ProviderChatFinto]:
    """Il provider finto della pagina: i test gli aggiungono le risposte prima di chiedere."""
    finto = ProviderChatFinto([])
    nicegui_app.state.chat_di_test = (finto, IncorporatoreFinto())
    yield finto
    del nicegui_app.state.chat_di_test


def _programma(provider: ProviderChatFinto, *risposte: Any) -> None:
    provider._risposte.extend(risposte)


async def _messaggi(fabbrica: Fabbrica) -> int:
    async with fabbrica() as session:
        return await session.scalar(select(func.count()).select_from(ChatMessage))


async def _chiedi(user: User, domanda: str) -> None:
    user.find(marker="domanda").type(domanda)
    user.find(marker="chiedi").click()


async def _offerta_lidl(fabbrica: Fabbrica) -> None:
    async with fabbrica() as session, session.begin():
        flyer = await session.scalar(
            insert(Flyer)
            .values(
                user_id=UID,
                catena="lidl",
                validita_da=date(2026, 11, 23),
                validita_a=date(2026, 11, 29),
                tipo="settimanale",
                sha256="a" * 64,
            )
            .returning(Flyer.id)
        )
        await session.execute(
            insert(Offer).values(
                user_id=UID,
                flyer_id=flyer,
                pagina=3,
                testo_grezzo="Tonno all'olio 3x80 g",
                validita_da=date(2026, 11, 23),
                validita_a=date(2026, 11, 29),
                fonte="volantino",
                fonte_id=flyer,
            )
        )


async def test_domanda_e_risposta_con_le_fonti_restano_dopo_il_ricaricamento(
    provider: ProviderChatFinto, user: User, fabbrica: Fabbrica
) -> None:
    await _offerta_lidl(fabbrica)
    _programma(
        provider,
        risposta_tool(("offerte_valide", {"testo": "tonno"})),
        risposta_testo("Sì: tonno all'olio da Lidl."),
    )
    await entra(user)
    await user.open(PERCORSO)
    await user.should_see(marker="esempio-0")

    await _chiedi(user, "C'è il tonno in offerta?")

    await user.should_see("Sì: tonno all'olio da Lidl.", retries=ATTESA)
    await user.should_see(marker="messaggio-utente")
    await user.should_see("Fonti: offerte Lidl, volantino valido fino al 29/11, pagina 3")
    await user.should_not_see(marker="sto-cercando")
    assert user.find(marker="domanda").elements.pop().value == ""
    assert await _messaggi(fabbrica) == 2

    await user.open(PERCORSO)
    await user.should_see("C'è il tonno in offerta?")
    await user.should_see("Sì: tonno all'olio da Lidl.")
    await user.should_not_see(marker="esempio-0")


async def test_una_domanda_d_esempio_si_chiede_con_un_clic(
    provider: ProviderChatFinto, user: User, fabbrica: Fabbrica
) -> None:
    _programma(provider, risposta_testo("Niente sta finendo."))
    await entra(user)
    await user.open(PERCORSO)

    user.find(marker="esempio-0").click()

    await user.should_see("Niente sta finendo.", retries=ATTESA)
    await user.should_see("Fonti: nessun dato consultato")
    assert provider.chiamate[0].messaggi[-1].testo == "Cosa mi sta finendo?"


async def test_nuova_conversazione_riparte_vuota(
    provider: ProviderChatFinto, user: User, fabbrica: Fabbrica
) -> None:
    _programma(provider, risposta_testo("Prima risposta."))
    await entra(user)
    await user.open(PERCORSO)
    await _chiedi(user, "Prima domanda")
    await user.should_see("Prima risposta.", retries=ATTESA)

    user.find(marker="nuova-conversazione").click()

    await user.should_not_see("Prima risposta.", retries=ATTESA)
    await user.should_see(marker="esempio-0")
    await user.open(PERCORSO)
    await user.should_not_see("Prima domanda")
    assert await _messaggi(fabbrica) == 2  # archiviati, non cancellati


async def test_errore_del_servizio_mostra_il_messaggio_in_grigio(
    provider: ProviderChatFinto, user: User, fabbrica: Fabbrica
) -> None:
    _programma(provider, ConnectionError("rete"))
    await entra(user)
    await user.open(PERCORSO)

    await _chiedi(user, "Quanto ho speso?")

    await user.should_see(marker="messaggio-errore", retries=ATTESA)
    await user.should_see(MESSAGGIO_ERRORE)


async def test_domanda_rifiutata_dai_limiti_non_chiama_il_modello_ne_si_salva(
    provider: ProviderChatFinto, user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def rifiuta(*args: Any, **kwargs: Any) -> str:
        return "L'account demo ha fatto le 40 domande di oggi. Riprova domani."

    # Il punto d'aggancio dei limiti (ticket 07).
    monkeypatch.setattr("spesometro_db.chat_risposta.controlla_ammissione_chat", rifiuta)
    await entra(user)
    await user.open(PERCORSO)

    await _chiedi(user, "Cosa mi sta finendo?")

    await user.should_see("40 domande di oggi", retries=ATTESA)
    assert provider.chiamate == []
    assert await _messaggi(fabbrica) == 0
