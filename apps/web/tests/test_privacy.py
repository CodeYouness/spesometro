"""Pagina `/privacy` (spec guardrail S4, ticket 05): pubblica, titolare e contatto dalle
variabili (valori finti), link da login e piè di pagina. Nessun dato personale reale."""

from collections.abc import Iterator

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_web.middleware import percorso_pubblico
from spesometro_web.privacy.testi import SUB_PROCESSOR

TITOLARE = "Titolare Finto"
CONTATTO = "privacy@example.org"


@pytest.fixture
def privacy_configurata() -> Iterator[None]:
    nicegui_app.state.privacy_titolare_di_test = TITOLARE
    nicegui_app.state.privacy_contatto_di_test = CONTATTO
    yield
    del nicegui_app.state.privacy_titolare_di_test
    del nicegui_app.state.privacy_contatto_di_test


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


def test_privacy_e_un_percorso_pubblico() -> None:
    assert percorso_pubblico("/privacy")


@pytest.mark.usefixtures("privacy_configurata")
async def test_senza_login_la_pagina_mostra_titolare_e_contatto(user: User) -> None:
    await user.open("/privacy")

    await user.should_see(f"Titolare del trattamento: {TITOLARE}")
    await user.should_see(f"Contatto: {CONTATTO}")
    await user.should_see(marker="sub-processor")
    await user.should_see("Garante per la protezione dei dati personali")


async def test_la_pagina_dice_del_riuso_dei_volantini_tra_account(user: User) -> None:
    await user.open("/privacy")

    await user.should_see(
        "Le offerte lette da un volantino possono essere riusate per un altro account che carica "
        "lo stesso identico file; nessun altro dato passa tra account."
    )


async def test_senza_variabili_la_pagina_dice_da_configurare(user: User) -> None:
    await user.open("/privacy")

    await user.should_see("Titolare del trattamento: da configurare")
    await user.should_see("Contatto: da configurare")


async def test_la_tabella_ha_un_dpa_per_ogni_fornitore_e_niente_openai(user: User) -> None:
    await user.open("/privacy")

    for fornitore in SUB_PROCESSOR:
        await user.should_see(marker=f"dpa-{fornitore.nome.split()[0].lower()}")
        assert fornitore.dpa.startswith("https://")
    assert not any("OpenAI" in f.nome for f in SUB_PROCESSOR)


async def test_il_login_ha_il_link_alla_privacy(user: User) -> None:
    await user.open("/login")

    await user.should_see(marker="link-privacy")
    user.find(marker="link-privacy").click()
    await user.should_see("Titolare del trattamento: da configurare")


@pytest.mark.parametrize("percorso", ["/", "/lista"])
async def test_le_pagine_autenticate_hanno_il_link_nel_pie_di_pagina(
    user: User, percorso: str
) -> None:
    await _entra(user)

    await user.open(percorso)

    await user.should_see(marker="link-privacy")


def test_la_minimizzazione_non_promette_il_ritaglio() -> None:
    from spesometro_web.privacy.testi import SEZIONI

    minimizzazione = next(s for s in SEZIONI if s.titolo == "Minimizzazione")
    testo = " ".join(minimizzazione.paragrafi)

    assert "ritagl" not in testo.lower()
    assert "immagine intera" in testo
    assert "ridott" in testo
    assert "fornitore del modello" in testo


async def test_da_loggati_la_privacy_ha_il_menu(user: User) -> None:
    await _entra(user)

    await user.open("/privacy")

    await user.should_see("Titolare del trattamento: da configurare")
    await user.should_see(marker="menu")
    await user.should_not_see(marker="link-login")


async def test_senza_login_la_privacy_non_ha_il_menu(user: User) -> None:
    await user.open("/privacy")

    await user.should_see(marker="link-login")
    await user.should_not_see(marker="menu")
