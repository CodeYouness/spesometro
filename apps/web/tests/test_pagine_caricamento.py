"""Le due pagine di caricamento: messaggi dei file respinti e lettura limitata (S5-13, ADR 0044)."""

import asyncio

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_web.limiti_file import CARICAMENTI_INSIEME
from spesometro_web.salvataggio import pagina_caricamento as scontrini
from spesometro_web.volantini import pagina_caricamento as volantini

PAGINE = [
    ("/scontrini/carica", "caricamento", scontrini),
    ("/volantini/carica", "caricamento-volantino", volantini),
]


class _FileLento(ui.upload.SmallFileUpload):
    """Un file la cui lettura aspetta `via`: `in_lettura` conta quelli aperti adesso."""

    in_lettura = 0
    via: asyncio.Event

    async def read(self) -> bytes:
        type(self).in_lettura += 1
        await self.via.wait()
        type(self).in_lettura -= 1
        return await super().read()


class _FileMaiLetto(ui.upload.SmallFileUpload):
    def size(self) -> int:
        return 26 * 1024 * 1024

    async def read(self) -> bytes:
        raise AssertionError("un file oltre il limite non si legge")


async def _uploader(user: User, percorso: str, marker: str) -> ui.upload:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")
    return await _apri(user, percorso, marker)


async def _apri(user: User, percorso: str, marker: str) -> ui.upload:
    await user.open(percorso)
    uploader = user.find(marker=marker).elements.pop()
    assert isinstance(uploader, ui.upload)
    return uploader


@pytest.mark.parametrize(("percorso", "marker", "modulo"), PAGINE)
async def test_un_file_respinto_dal_browser_o_dal_server_dice_tutti_i_limiti(
    user: User, percorso: str, marker: str, modulo
) -> None:
    await _uploader(user, percorso, marker)

    user.find(marker=marker).trigger("rejected")
    await user.should_see(
        modulo.MESSAGGIO_FILE_RESPINTI if modulo is volantini else modulo.MESSAGGIO_FILE_RESPINTO
    )

    user.find(marker=marker).trigger("failed")
    await user.should_see(modulo.MESSAGGIO_INVIO_FALLITO)


def test_i_messaggi_nominano_ogni_limite() -> None:
    for limite in ("25 MB", "60 immagini", "5 MB", "40 MB in tutto"):
        assert limite in volantini.MESSAGGIO_FILE_RESPINTI
        assert limite in volantini.MESSAGGIO_INVIO_FALLITO
    assert "5 MB" in scontrini.MESSAGGIO_FILE_RESPINTO


async def test_l_uploader_dei_volantini_porta_i_limiti_del_browser(user: User) -> None:
    uploader = await _uploader(user, "/volantini/carica", "caricamento-volantino")

    mb = 1024 * 1024
    assert uploader.props["max-files"] == 60
    assert uploader.props["max-file-size"] == 25 * mb
    assert uploader.props["max-total-size"] == 40 * mb


@pytest.mark.parametrize(("percorso", "marker", "modulo"), PAGINE)
async def test_un_file_oltre_il_limite_non_si_legge(
    user: User, percorso: str, marker: str, modulo
) -> None:
    uploader = await _uploader(user, percorso, marker)

    await uploader.handle_uploads([_FileMaiLetto("x.png", "image/png", b"")])

    await user.should_see("troppo grande: il massimo è", retries=20)


@pytest.mark.parametrize(("percorso", "marker", "modulo"), PAGINE)
async def test_al_piu_due_caricamenti_tengono_i_file_in_memoria(
    user: User, percorso: str, marker: str, modulo
) -> None:
    uploader = await _uploader(user, percorso, marker)
    _FileLento.via, _FileLento.in_lettura = asyncio.Event(), 0

    for _ in range(4):
        await uploader.handle_uploads([_FileLento("x.png", "image/png", b"testo")])
    await asyncio.sleep(0.1)

    assert _FileLento.in_lettura == CARICAMENTI_INSIEME == 2
    _FileLento.via.set()
    await user.should_see("Formato non accettato", retries=20)
    assert _FileLento.in_lettura == 0


async def test_le_due_pagine_si_dividono_gli_stessi_posti(user: User) -> None:
    (percorso, marker, _), (altro_percorso, altro_marker, _) = PAGINE
    uploader = [
        await _uploader(user, percorso, marker),
        await _apri(user, altro_percorso, altro_marker),
    ]
    _FileLento.via, _FileLento.in_lettura = asyncio.Event(), 0

    for _ in range(2):
        for u in uploader:
            await u.handle_uploads([_FileLento("x.png", "image/png", b"testo")])
    await asyncio.sleep(0.1)

    assert _FileLento.in_lettura == CARICAMENTI_INSIEME
    _FileLento.via.set()
    await user.should_see("Formato non accettato", retries=20)
