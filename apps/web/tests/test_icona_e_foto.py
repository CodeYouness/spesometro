"""L'icona sul telefono e i tasti della foto, senza database (S6-2).

La riduzione della foto gira nel browser: la prova `scripts/prova_foto.js`, a mano. Qui si
controlla che i suoi limiti siano quelli del server.
"""

import json
import re
import uuid

import pytest
from nicegui import ui
from nicegui.testing import User
from PIL import Image
from spesometro_core.riduzione_immagine import LATO_MAX_PX
from spesometro_web.icona import PASSI
from spesometro_web.inesistente import TITOLO_NON_DISPONIBILE
from spesometro_web.salvataggio.caricamento import DIMENSIONE_MASSIMA_BYTE
from spesometro_web.salvataggio.foto import MESSAGGIO_INVIO_FALLITO
from spesometro_web.stile.tema import CARTELLA_STATICA, PERCORSO_STATICO

SALVATAGGIO = "spesometro_web.salvataggio"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


def _manifest() -> dict[str, object]:
    return json.loads((CARTELLA_STATICA / "manifest.webmanifest").read_text())


def test_il_manifest_apre_l_app_a_tutto_schermo_e_le_sue_icone_esistono() -> None:
    manifest = _manifest()

    assert manifest["start_url"] == "/?da=icona"
    assert manifest["display"] == "standalone"
    lati = set()
    for icona in manifest["icons"]:  # type: ignore[attr-defined]
        assert icona["src"].startswith(f"{PERCORSO_STATICO}/")
        file = CARTELLA_STATICA / icona["src"].removeprefix(f"{PERCORSO_STATICO}/")
        with Image.open(file) as immagine:
            assert f"{immagine.width}x{immagine.height}" == icona["sizes"]
            lati.add(immagine.width)
    assert lati == {192, 512}
    with Image.open(CARTELLA_STATICA / "icone" / "apple-touch-icon.png") as apple:
        assert apple.size == (180, 180)
        assert apple.mode == "RGB"  # iOS mette il nero al posto della trasparenza


async def test_manifest_icone_e_js_si_leggono_senza_sessione(user: User) -> None:
    pagina = (await user.http_client.get("/login")).text
    assert f'rel="manifest" href="{PERCORSO_STATICO}/manifest.webmanifest' in pagina
    assert 'rel="apple-touch-icon"' in pagina
    assert 'name="apple-mobile-web-app-title"' in pagina

    for file, tipo in (
        ("manifest.webmanifest", "application/manifest+json"),
        ("icone/icona-192.png", "image/png"),
        ("icone/icona-512.png", "image/png"),
        ("icone/apple-touch-icon.png", "image/png"),
        ("foto.js", "javascript"),
    ):
        risposta = await user.http_client.get(f"{PERCORSO_STATICO}/{file}")
        assert risposta.status_code == 200
        assert tipo in risposta.headers["content-type"]


def test_i_limiti_della_foto_nel_browser_sono_quelli_del_server() -> None:
    js = (CARTELLA_STATICA / "foto.js").read_text()

    larghezza = re.search(r"LARGHEZZA_MASSIMA = (\d+);", js)
    assert larghezza is not None and int(larghezza[1]) == LATO_MAX_PX
    peso = re.search(r"PESO_MASSIMO = (\d+) \* 1024 \* 1024;", js)
    assert peso is not None and int(peso[1]) * 1024 * 1024 == DIMENSIONE_MASSIMA_BYTE


async def test_la_guida_ha_i_passi_dei_due_telefoni(user: User) -> None:
    await _entra(user)
    await user.open("/icona")

    for telefono, passi in PASSI.items():
        await user.should_see(telefono)
        for passo in passi:
            await user.should_see(passo)


async def test_il_menu_porta_agli_scontrini_e_alla_guida(user: User) -> None:
    await _entra(user)
    for marker, percorso in (("link-scontrini", "/scontrini"), ("link-icona", "/icona")):
        (voce,) = user.find(marker=marker).elements
        assert voce.props["href"] == percorso


async def test_la_home_aperta_dall_icona_e_la_home_e_porta_alla_guida(user: User) -> None:
    await _entra(user)
    await user.open("/?da=icona")

    await user.should_see(marker="frase-apertura")
    await user.should_see(marker="link-metti-icona")


@pytest.mark.parametrize("percorso", ["/icona", "/scontrini", "/scontrini/salvato/x"])
async def test_senza_sessione_le_pagine_nuove_rimandano_al_login(user: User, percorso: str) -> None:
    await user.open(percorso)
    await user.should_see(marker="accedi")


async def test_foto_apre_la_fotocamera_e_galleria_no(user: User) -> None:
    await _entra(user)
    await user.open("/scontrini/carica")

    (fotocamera,) = user.find(marker="foto-fotocamera").elements
    (galleria,) = user.find(marker="foto-galleria").elements
    (barra,) = user.find(marker="barra-foto-input").elements
    for scelta in (fotocamera, galleria, barra):
        assert (scelta.props["type"], scelta.props["accept"]) == ("file", "image/*")
    assert fotocamera.props["capture"] == barra.props["capture"] == "environment"
    assert "capture" not in galleria.props


async def test_la_barra_c_e_in_ogni_pagina_e_dice_se_la_foto_non_parte(user: User) -> None:
    await _entra(user)
    await user.open("/icona")
    (uploader,) = user.find(kind=ui.upload).elements
    # Nascosto solo dal CSS: NiceGUI rifiuta l'invio a un uploader non visibile.
    assert uploader.visible and "sc-nascosta" in uploader.classes

    user.find(marker="caricamento-barra").trigger("failed")

    await user.should_see(MESSAGGIO_INVIO_FALLITO)


@pytest.mark.parametrize("percorso", ["/scontrini", f"/scontrini/salvato/{uuid.uuid4()}"])
async def test_col_database_giu_le_pagine_nuove_lo_dicono(
    user: User, percorso: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def giu(*_: object, **__: object) -> None:
        raise ConnectionRefusedError("LATTE 2,58")

    monkeypatch.setattr(f"{SALVATAGGIO}.pagina_elenco.lavori_in_elenco", giu)
    monkeypatch.setattr(f"{SALVATAGGIO}.pagina_riepilogo.abbinamento_in_corso", giu)
    await _entra(user)

    await user.open(percorso)

    await user.should_see(TITOLO_NON_DISPONIBILE)
    assert "ConnectionRefusedError" in caplog.text
    assert "LATTE" not in caplog.text
