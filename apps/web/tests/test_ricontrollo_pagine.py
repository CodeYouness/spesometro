"""Una sessione che non vale più si chiude ovunque (S5-16): richieste, schede aperte, «Esci»."""

from datetime import timedelta

from nicegui import Client, app
from nicegui.testing import User
from spesometro_web.controllo_sessioni import (
    LIMITE_SENZA_CONTROLLO,
    VALIDITA_ESITO,
    VALIDITA_GUASTO,
)
from spesometro_web.middleware import TESTO_NON_DISPONIBILE

from apps.web.tests.aiuti_schede import Scheda, aspetta_chiusura, giro_di_ricontrollo


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _scheda(user: User) -> Scheda:
    return Scheda(await user.open("/con-gestore"))


def _togli_la_riga() -> None:
    app.state.archivio_di_test.aperte.clear()


def _passa(tempo: timedelta) -> None:
    app.state.orologio_di_test.adesso += tempo


def _in_sessione(user: User) -> dict[str, object]:
    with user:
        return dict(app.storage.user)


async def test_dopo_il_controllo_la_richiesta_va_al_login_e_la_sessione_e_vuota(
    user: User,
) -> None:
    await _entra(user)
    _togli_la_riga()

    await user.open("/altra")
    await user.should_see(marker="pagina-altra")  # entro il minuto

    _passa(VALIDITA_ESITO)
    await user.open("/altra")
    await user.should_see(marker="accedi")
    assert _in_sessione(user) == {}


async def test_dopo_il_controllo_un_evento_della_scheda_non_esegue_il_gestore(user: User) -> None:
    await _entra(user)
    scheda = await _scheda(user)
    scheda.premi()
    assert app.state.gestore_di_test == 1
    _togli_la_riga()
    _passa(VALIDITA_ESITO)

    await giro_di_ricontrollo(scheda.client)
    await aspetta_chiusura(user, scheda.client)

    scheda.premi()
    assert app.state.gestore_di_test == 1


async def test_il_controllo_di_una_richiesta_chiude_anche_le_schede_aperte(user: User) -> None:
    await _entra(user)
    scheda = await _scheda(user)
    _togli_la_riga()
    _passa(VALIDITA_ESITO)

    risposta = await user.http_client.get("/altra")

    assert risposta.headers["location"].startswith("/login")
    await aspetta_chiusura(user, scheda.client)
    scheda.premi()
    assert app.state.gestore_di_test == 0


async def test_esci_chiude_le_altre_schede_dello_stesso_browser(user: User) -> None:
    await _entra(user)
    altra = await _scheda(user)
    questa = await user.open("/")
    assert altra.client.id in Client.instances

    user.find(marker="esci").click()

    await aspetta_chiusura(user, questa)
    assert altra.client.id not in Client.instances
    altra.premi()
    assert app.state.gestore_di_test == 0


async def test_il_ricontrollo_di_una_sessione_valida_lascia_la_pagina(user: User) -> None:
    await _entra(user)
    scheda = await _scheda(user)
    _passa(VALIDITA_ESITO)

    await giro_di_ricontrollo(scheda.client)

    scheda.premi()
    assert app.state.gestore_di_test == 1


async def test_col_database_giu_nessuno_esce(user: User) -> None:
    await _entra(user)
    scheda = await _scheda(user)
    app.state.archivio_di_test.guasto = True
    _passa(VALIDITA_ESITO)

    await giro_di_ricontrollo(scheda.client)
    scheda.premi()
    assert app.state.gestore_di_test == 1
    await user.open("/altra")

    await user.should_see(marker="pagina-altra")
    assert _in_sessione(user)["email"] == "a@b.it"


async def test_col_database_giu_da_mezz_ora_servizio_non_disponibile_e_la_sessione_resta(
    user: User,
) -> None:
    await _entra(user)
    archivio = app.state.archivio_di_test
    archivio.guasto = True
    _passa(VALIDITA_ESITO)
    assert (await user.http_client.get("/altra")).status_code == 200  # il guasto comincia qui
    _passa(LIMITE_SENZA_CONTROLLO)

    risposta = await user.http_client.get("/altra")
    assert (risposta.status_code, risposta.text) == (503, TESTO_NON_DISPONIBILE)
    assert (await user.http_client.get("/privacy")).status_code == 200

    archivio.guasto = False
    _passa(VALIDITA_GUASTO)
    await user.open("/altra")
    await user.should_see(marker="pagina-altra")


async def test_un_id_di_sessione_appena_nato_non_legge_il_database(user: User) -> None:
    for _ in range(3):
        user.http_client.cookies.clear()
        await user.http_client.get("/altra", headers={"cookie": "session=non-firmato"})

    assert app.state.archivio_di_test.letture == 0


async def test_un_id_firmato_senza_riga_si_cerca_una_volta_al_minuto(user: User) -> None:
    await user.http_client.get("/login")  # il cookie firmato
    for _ in range(3):
        await user.http_client.get("/altra")
    assert app.state.archivio_di_test.letture == 1

    _passa(VALIDITA_ESITO)
    await user.http_client.get("/altra")
    assert app.state.archivio_di_test.letture == 2
