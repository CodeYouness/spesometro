"""Caricamento senza database (in CI): parti pure del `Job` accodato, login e link dalla home.

Il flusso con il database è in `integration/test_caricamento.py`.
"""

import asyncio
import io
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User
from PIL import Image
from spesometro_web.salvataggio.caricamento import (
    BozzaGiaAperta,
    GiaSalvato,
    Rifiuto,
    carica_scontrino,
    doppione,
    impronta,
    motivo_rifiuto,
    payload_job,
    percorso_oggetto,
)
from spesometro_web.salvataggio.foto import MESSAGGIO_ERRORE, messaggio_gia_salvato
from spesometro_web.salvataggio.letture import ScontrinoSalvato
from spesometro_web.storage import ErroreStorage, StorageFinto

SINTETICI = Path(__file__).parents[3] / "packages" / "core" / "tests" / "sintetici"
CINQUE_MB = 5 * 1024 * 1024
PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"

USER_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
JOB_ID = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
# sha256("abc"), vettore di prova di FIPS 180-2.
SHA256_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_l_impronta_e_lo_sha256_esadecimale_dei_byte() -> None:
    assert impronta(b"abc") == SHA256_ABC


def test_byte_diversi_hanno_impronte_diverse() -> None:
    assert impronta(b"abc") != impronta(b"abd")


def test_il_percorso_dell_oggetto_e_utente_barra_job() -> None:
    assert percorso_oggetto(USER_ID, JOB_ID) == (
        "11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    )


def test_il_payload_porta_impronta_e_percorso() -> None:
    assert payload_job(b"abc", USER_ID, JOB_ID) == {
        "impronta": SHA256_ABC,
        "percorso": "11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    }


def _scontrino(formato: str) -> bytes:
    """Lo scontrino sintetico semplice, convertito nel formato chiesto."""
    if formato == "PNG":
        return (SINTETICI / "semplice.png").read_bytes()
    buffer = io.BytesIO()
    with Image.open(SINTETICI / "semplice.png") as immagine:
        immagine.convert("RGB").save(buffer, format=formato)
    return buffer.getvalue()


def _riempito_fino_a(contenuto: bytes, dimensione: int) -> bytes:
    """Byte in coda dopo l'immagine: il formato resta riconoscibile dall'intestazione."""
    return contenuto + b"\0" * (dimensione - len(contenuto))


@pytest.mark.parametrize("formato", ["JPEG", "PNG", "WEBP"])
def test_jpeg_png_e_webp_entro_5_mb_sono_accettati(formato: str) -> None:
    assert motivo_rifiuto(_scontrino(formato)) is None


def test_lo_screenshot_lungo_e_accettato() -> None:
    assert motivo_rifiuto((SINTETICI / "lungo.png").read_bytes()) is None


def test_un_file_di_5_mb_esatti_e_accettato() -> None:
    assert motivo_rifiuto(_riempito_fino_a(_scontrino("PNG"), CINQUE_MB)) is None


def test_un_file_di_5_mb_piu_1_byte_e_troppo_grande() -> None:
    contenuto = _riempito_fino_a(_scontrino("PNG"), CINQUE_MB + 1)

    assert motivo_rifiuto(contenuto) is Rifiuto.TROPPO_GRANDE


def test_la_dimensione_si_controlla_anche_se_il_formato_non_e_accettato() -> None:
    assert motivo_rifiuto(b"x" * (CINQUE_MB + 1)) is Rifiuto.TROPPO_GRANDE


@pytest.mark.parametrize(
    "contenuto",
    [
        pytest.param(b"non sono una foto, anche se mi chiamo scontrino.jpg", id="testo"),
        pytest.param(b"", id="vuoto"),
        # L'intestazione di un JPEG senza il resto: non basta la firma iniziale.
        pytest.param(b"\xff\xd8\xff" + b"\0" * 64, id="firma-jpeg-e-basta"),
    ],
)
def test_un_contenuto_che_non_e_un_immagine_ha_formato_non_accettato(contenuto: bytes) -> None:
    assert motivo_rifiuto(contenuto) is Rifiuto.FORMATO_NON_ACCETTATO


@pytest.mark.parametrize(
    "contenuto",
    [pytest.param(PDF, id="pdf"), pytest.param(_scontrino("GIF"), id="gif")],
)
def test_pdf_e_gif_hanno_formato_non_accettato(contenuto: bytes) -> None:
    assert motivo_rifiuto(contenuto) is Rifiuto.FORMATO_NON_ACCETTATO


@pytest.mark.parametrize("marca", [b"heic", b"heix", b"mif1"])
def test_una_foto_heic_dice_che_cosa_fare(marca: bytes) -> None:
    contenuto = b"\0\0\0\x18ftyp" + marca + b"\0" * 64

    assert motivo_rifiuto(contenuto) is Rifiuto.HEIC
    assert "HEIC" in Rifiuto.HEIC.messaggio
    # Un altro contenitore della stessa famiglia (un video) non è una foto HEIC.
    assert motivo_rifiuto(b"\0\0\0\x18ftypisom" + b"\0" * 64) is Rifiuto.FORMATO_NON_ACCETTATO


def test_una_foto_heic_oltre_il_limite_e_troppo_grande() -> None:
    contenuto = b"\0\0\0\x18ftypheic" + b"\0" * CINQUE_MB
    assert motivo_rifiuto(contenuto) is Rifiuto.TROPPO_GRANDE


def test_un_messaggio_in_italiano_per_ogni_motivo() -> None:
    assert Rifiuto.TROPPO_GRANDE.messaggio == "File troppo grande: il massimo è 5 MB."
    assert Rifiuto.FORMATO_NON_ACCETTATO.messaggio == (
        "Formato non accettato: carica una foto o uno screenshot JPEG, PNG o WEBP."
    )


# --- Doppione per impronta: la decisione, presi i risultati delle ricerche (ticket 11) --------

SALVATO = ScontrinoSalvato(data_ora=datetime(2026, 11, 2, 18, 45), totale=Decimal("11.40"))


def test_con_lo_scontrino_gia_salvato_il_caricamento_e_respinto_con_quello_scontrino() -> None:
    assert doppione(SALVATO, None) == GiaSalvato(SALVATO)


def test_con_una_bozza_aperta_l_utente_e_portato_a_quella_bozza() -> None:
    assert doppione(None, JOB_ID) == BozzaGiaAperta(JOB_ID)


def test_senza_scontrino_salvato_ne_bozza_aperta_il_caricamento_procede() -> None:
    assert doppione(None, None) is None


def test_con_scontrino_salvato_e_bozza_aperta_vince_lo_scontrino_salvato() -> None:
    assert doppione(SALVATO, JOB_ID) == GiaSalvato(SALVATO)


def test_il_file_gia_salvato_e_respinto_con_data_e_totale_dello_scontrino() -> None:
    assert messaggio_gia_salvato(SALVATO) == (
        "File già caricato: lo scontrino è già salvato (02/11/2026 18:45, totale 11,40 €)."
    )


@pytest.mark.parametrize(
    "percorso", ["/scontrini/carica", "/scontrini/job/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"]
)
async def test_senza_sessione_caricamento_e_job_rimandano_al_login(
    user: User, percorso: str
) -> None:
    await user.open(percorso)

    await user.should_see(marker="accedi")


async def test_dalla_home_si_arriva_al_caricamento(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")

    user.find(marker="link-caricamento").click()

    await user.should_see(marker="caricamento")


# --- Database giù dopo lo Storage: nessun originale orfano ------------------------------------


class _DatabaseGiu:
    """Una session factory il cui database non risponde: ogni sessione solleva `errore`."""

    def __init__(self, errore: BaseException) -> None:
        self.errore = errore

    def __call__(self) -> object:
        raise self.errore


class _StorageCheNonElimina(StorageFinto):
    async def elimina(self, percorso: str) -> None:
        raise ErroreStorage("Storage: elimina non riuscita (HTTP 503)")


async def _carica_col_database_giu(storage: StorageFinto, errore: BaseException) -> None:
    await carica_scontrino(
        _DatabaseGiu(errore),  # type: ignore[arg-type]
        storage,
        user_id=USER_ID,
        contenuto=(SINTETICI / "semplice.png").read_bytes(),
        content_type="image/png",
    )


async def test_se_l_accodamento_fallisce_l_originale_esce_dallo_storage_e_l_errore_sale() -> None:
    storage = StorageFinto()

    with pytest.raises(ConnectionRefusedError):
        await _carica_col_database_giu(storage, ConnectionRefusedError())

    assert storage.oggetti == {}


async def test_se_anche_l_eliminazione_fallisce_sale_l_errore_del_database() -> None:
    storage = _StorageCheNonElimina()

    with pytest.raises(ConnectionRefusedError):
        await _carica_col_database_giu(storage, ConnectionRefusedError())


async def test_una_cancellazione_durante_l_accodamento_sale() -> None:
    with pytest.raises(asyncio.CancelledError):
        await _carica_col_database_giu(StorageFinto(), asyncio.CancelledError())


async def test_col_database_giu_la_pagina_dice_di_riprovare_e_azzera_l_uploader(
    user: User,
) -> None:
    # Senza `dipendenze_di_test` l'engine di `nicegui_main.py` punta a un database che non c'è.
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")
    await user.open("/scontrini/carica")
    caricamento = user.find(marker="caricamento").elements.pop()
    assert isinstance(caricamento, ui.upload)
    contenuto = (SINTETICI / "semplice.png").read_bytes()

    await caricamento.handle_uploads(
        [ui.upload.SmallFileUpload("semplice.png", "image/png", contenuto)]
    )

    await user.should_see(MESSAGGIO_ERRORE, retries=20)
    await user.should_not_see(marker="stato-job")
