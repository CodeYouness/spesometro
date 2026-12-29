"""La sessione dopo un deploy (ADR 0042): lo storage di NiceGUI è vuoto, il cookie c'è ancora."""

from datetime import UTC, datetime, timedelta

import pytest
from nicegui import app
from nicegui.testing import User
from spesometro_web.archivio_sessioni import ArchivioPostgres, Guasto
from spesometro_web.controllo_sessioni import VALIDITA_GUASTO
from spesometro_web.cornice import TESTO_USCITA_NON_RIUSCITA
from spesometro_web.pagine import MESSAGGIO_SERVIZIO_NON_DISPONIBILE

ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # come in nicegui_main.py


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


def _container_nuovo(user: User) -> None:
    with user:
        app.storage.user.clear()


async def test_dopo_un_deploy_si_resta_nella_pagina(user: User) -> None:
    await _entra(user)
    _container_nuovo(user)

    await user.open("/altra")

    await user.should_see(marker="pagina-altra")
    with user:
        assert app.storage.user["email"] == "a@b.it"


async def test_il_ripristino_non_allunga_la_scadenza(user: User) -> None:
    await _entra(user)
    login = ADESSO - timedelta(days=20)
    aperte = app.state.archivio_di_test.aperte
    (id_sessione,) = aperte
    vecchia = aperte[id_sessione]
    aperte[id_sessione] = type(vecchia)(vecchia.user_id, vecchia.email, login)
    _container_nuovo(user)

    await user.open("/altra")

    await user.should_see(marker="pagina-altra")
    with user:
        assert app.storage.user["login_at"] == login.isoformat()


async def test_chi_e_uscito_resta_fuori_dopo_un_deploy(user: User) -> None:
    await _entra(user)
    user.find(marker="esci").click()
    await user.should_see(marker="accedi")
    _container_nuovo(user)

    await user.open("/altra")

    await user.should_see(marker="accedi")


async def test_col_database_giu_non_si_entra(user: User) -> None:
    app.state.archivio_di_test.guasto = True
    await user.open("/login")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()

    await user.should_see(MESSAGGIO_SERVIZIO_NON_DISPONIBILE)
    with user:
        assert dict(app.storage.user) == {}


async def test_una_sessione_scaduta_si_toglie_anche_dall_archivio(user: User) -> None:
    await _entra(user)
    with user:
        app.storage.user["login_at"] = (ADESSO - timedelta(days=31)).isoformat()

    await user.open("/altra")

    await user.should_see(marker="accedi")
    assert app.state.archivio_di_test.aperte == {}


async def test_col_database_giu_non_si_esce_a_meta(user: User) -> None:
    await _entra(user)
    app.state.archivio_di_test.guasto = True

    user.find(marker="esci").click()

    await user.should_see(TESTO_USCITA_NON_RIUSCITA)
    await user.open("/altra")
    await user.should_see(marker="pagina-altra")


async def test_col_database_giu_dopo_un_deploy_si_va_al_login(user: User) -> None:
    await _entra(user)
    _container_nuovo(user)
    app.state.archivio_di_test.guasto = True
    await user.open("/altra")
    await user.should_see(marker="accedi")

    app.state.archivio_di_test.guasto = False
    app.state.orologio_di_test.adesso += VALIDITA_GUASTO
    await user.open("/altra")

    await user.should_see(marker="pagina-altra")


async def test_senza_cookie_nessuna_lettura_del_database(user: User) -> None:
    await user.http_client.get("/altra")
    assert app.state.archivio_di_test.letture == 0


async def test_il_cookie_vale_30_giorni_e_si_rinnova_a_ogni_pagina(user: User) -> None:
    await _entra(user)

    for _ in range(2):
        risposta = await user.http_client.get("/altra")
        assert "Max-Age=2592000" in risposta.headers["set-cookie"]


async def test_l_archivio_non_solleva_e_non_scrive_dati_nel_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fabbrica_guasta() -> None:
        raise ConnectionRefusedError("a@b.it")

    archivio = ArchivioPostgres(fabbrica_guasta, lambda: ADESSO)  # type: ignore[arg-type]

    assert await archivio.leggi("s") == Guasto()
    assert await archivio.elimina("s") is False
    assert "ConnectionRefusedError" in caplog.text
    assert "a@b.it" not in caplog.text
