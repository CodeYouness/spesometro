"""404 in italiano (rifiniture 09): percorso sconosciuto, con la cornice da loggati."""

from nicegui.testing import User
from spesometro_web.inesistente import TESTO_INESISTENTE, TITOLO_INESISTENTE


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def test_un_percorso_sconosciuto_e_una_pagina_italiana_con_la_cornice(user: User) -> None:
    await _entra(user)

    risposta = await user.http_client.get("/questa-pagina-non-esiste")

    assert risposta.status_code == 404
    assert TITOLO_INESISTENTE in risposta.text
    assert TESTO_INESISTENTE in risposta.text
    assert "Not Found" not in risposta.text
    assert "link-home" in risposta.text or "SPESOMETRO" in risposta.text


async def test_gli_endpoint_che_non_sono_pagine_restano_col_404_json(user: User) -> None:
    from nicegui import __version__

    risposta = await user.http_client.get(f"/_nicegui/{__version__}/libraries/non-esiste")

    assert risposta.status_code == 404
    assert risposta.json() == {"detail": 'library "non-esiste" not found'}
