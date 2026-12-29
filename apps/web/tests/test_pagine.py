"""Pagine /login e home con l'utente di test di NiceGUI (montaggio `ui.run_with`)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from nicegui import app
from nicegui.testing import User
from spesometro_web.sessione import utente_corrente_id

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # come in nicegui_main.py


async def _entra(user: User, password: str, email: str = "a@b.it") -> None:
    user.find(marker="email").type(email)
    user.find(marker="password").type(password)
    user.find(marker="accedi").click()


async def test_chi_non_e_entrato_viene_portato_al_login(user: User) -> None:
    await user.open("/")

    await user.should_see(marker="accedi")


async def test_login_porta_alla_home_con_email_e_user_id_in_sessione(user: User) -> None:
    await user.open("/")

    await _entra(user, "giusta", "a@b.it")

    await user.should_see(marker="email-utente")
    await user.should_see("a@b.it")
    with user:
        assert utente_corrente_id() == UID
        sessione = dict(app.storage.user)
    assert set(sessione) == {"user_id", "email", "login_at"}
    assert isinstance(datetime.fromisoformat(sessione["login_at"]), datetime)


@pytest.mark.parametrize(
    ("marker", "percorso"),
    [
        ("link-magazzino", "/magazzino"),
        ("link-lista", "/lista"),
        ("link-preferenze", "/preferenze"),
        ("link-volantini", "/volantini"),
        ("link-offerte", "/offerte"),
    ],
)
async def test_la_home_ha_i_link_a_magazzino_lista_volantini_e_offerte(
    user: User, marker: str, percorso: str
) -> None:
    await user.open("/login")

    await _entra(user, "giusta")

    await user.should_see(marker=marker)
    link = user.find(marker=marker).elements.pop()
    assert link.props["href"] == percorso


async def test_invio_nel_campo_password_vale_come_il_pulsante(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")

    user.find(marker="password").type("giusta").trigger("keydown.enter")

    await user.should_see(marker="email-utente")


async def test_credenziali_errate_mostrano_il_messaggio_generico_senza_sessione(user: User) -> None:
    await user.open("/login")

    await _entra(user, "sbagliata")

    await user.should_see("Email o password non corrette")
    await user.should_not_see(marker="email-utente")
    with user:
        assert dict(app.storage.user) == {}
        assert utente_corrente_id() is None


async def test_servizio_non_disponibile_ha_un_messaggio_diverso(user: User) -> None:
    await user.open("/login")

    await _entra(user, "offline")

    await user.should_see("Servizio di accesso non disponibile")
    await user.should_not_see("Email o password non corrette")


async def test_troppi_tentativi_hanno_un_messaggio_proprio(user: User) -> None:
    await user.open("/login")

    await _entra(user, "bloccato")

    await user.should_see("Riprova più tardi")
    await user.should_not_see("Email o password non corrette")
    await user.should_not_see("Servizio di accesso non disponibile")


async def test_un_tentativo_gia_in_corso_ha_un_messaggio_proprio(user: User) -> None:
    await user.open("/login")

    await _entra(user, "in corso")

    await user.should_see("Un altro tentativo di accesso è in corso")
    await user.should_not_see("Email o password non corrette")


async def test_l_indirizzo_del_login_e_x_real_ip(user: User) -> None:
    user.http_client.headers["X-Real-IP"] = "100.0.1.9"
    user.http_client.headers["X-Forwarded-For"] = "100.0.1.9, 100.0.0.7"
    await user.open("/login")

    await _entra(user, "indirizzo")

    await user.should_see("100.0.1.9")


async def test_dopo_il_login_si_torna_alla_pagina_richiesta(user: User) -> None:
    await user.open("/altra?x=1")

    await user.should_see(marker="accedi")
    await _entra(user, "giusta")

    await user.should_see(marker="pagina-altra")


@pytest.mark.parametrize(
    "esterno", ["https://evil.example/x", "//evil.example/x", "/\\evil.example"]
)
async def test_ritorno_esterno_viene_scartato_e_si_va_alla_home(user: User, esterno: str) -> None:
    await user.open(f"/login?redirect_to={quote(esterno)}")

    await _entra(user, "giusta")

    await user.should_see(marker="email-utente")


async def test_login_con_sessione_valida_porta_alla_home(user: User) -> None:
    await user.open("/login")
    await _entra(user, "giusta")
    await user.should_see(marker="email-utente")

    await user.open("/login")

    await user.should_see(marker="email-utente")
    await user.should_not_see(marker="accedi")


async def test_uscita_svuota_la_sessione_e_porta_al_login(user: User) -> None:
    await user.open("/login")
    await _entra(user, "giusta")
    await user.should_see(marker="email-utente")

    user.find(marker="esci").click()

    await user.should_see(marker="accedi")
    with user:
        assert dict(app.storage.user) == {}
    await user.open("/")
    await user.should_see(marker="accedi")


async def _entra_e_sposta_login(user: User, giorni_fa: float) -> None:
    await user.open("/login")
    await _entra(user, "giusta")
    await user.should_see(marker="email-utente")
    with user:
        app.storage.user["login_at"] = (ADESSO - timedelta(days=giorni_fa)).isoformat()


async def test_sessione_di_29_giorni_vale_ancora(user: User) -> None:
    await _entra_e_sposta_login(user, 29)

    await user.open("/altra")

    await user.should_see(marker="pagina-altra")


async def test_sessione_di_oltre_30_giorni_rimanda_al_login_e_viene_svuotata(user: User) -> None:
    await _entra_e_sposta_login(user, 30.001)

    await user.open("/altra?x=1")

    await user.should_see(marker="accedi")
    with user:
        assert dict(app.storage.user) == {}
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="pagina-altra")


async def test_login_con_sessione_scaduta_mostra_il_form(user: User) -> None:
    await _entra_e_sposta_login(user, 31)

    await user.open("/login")

    await user.should_see(marker="accedi")
    await user.should_not_see(marker="email-utente")


# --- Home col database giù ----------------------------------------------------------------


async def _bozze_illeggibili(user_id: uuid.UUID) -> list[object]:
    # Il pooler non risponde; il messaggio porta dati che non devono finire nei log.
    raise ConnectionRefusedError("LATTE PS UHT 1L 2,58")


@pytest.fixture
def _bozze_aperte_guaste() -> Iterator[None]:
    app.state.bozze_aperte_di_test = _bozze_illeggibili
    yield
    del app.state.bozze_aperte_di_test


@pytest.fixture
def user_database_giu(_bozze_aperte_guaste: None, user: User) -> User:
    # `_bozze_aperte_guaste` prima: il main file la legge quando il `user` lo esegue.
    return user


async def test_col_database_giu_la_home_si_apre_senza_elenco_delle_bozze(
    user_database_giu: User, caplog: pytest.LogCaptureFixture
) -> None:
    user = user_database_giu
    await user.open("/login")

    await _entra(user, "giusta")

    await user.should_see(marker="email-utente")
    await user.should_see(marker="esci")
    await user.should_see(marker="link-caricamento")
    await user.should_see(marker="link-magazzino")
    await user.should_see(marker="link-lista")
    await user.should_see(marker="link-preferenze")
    await user.should_see(marker="link-volantini")
    await user.should_see(marker="link-offerte")
    await user.should_not_see(marker="bozze-aperte")
    # Cornice e home «Scaffale» (design-ui): voci del telefono, menu, colonna «Da fare».
    for marker in (
        "frase-apertura",
        "da-fare",
        "legenda",
        "barra-offerte",
        "barra-lista",
        "barra-foto",
        "barra-magazzino",
        "barra-chat",
        "menu-volantini",
        "link-privacy",
    ):
        await user.should_see(marker=marker)
    assert "ConnectionRefusedError" in caplog.text
    assert "LATTE" not in caplog.text


async def test_la_pagina_di_accesso_dice_cosa_fa_l_app(user: User) -> None:
    from spesometro_web.presentazione_accesso import TESTO_FRASE

    await user.open("/login")

    await user.should_see(TESTO_FRASE)
    await user.should_see(marker="esempio")
    await user.should_not_see("Account demo")
    await user.should_see(marker="link-privacy")
