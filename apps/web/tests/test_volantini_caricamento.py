"""Caricamento dei volantini: file accettati, ordine, impronta e payload (puri, in CI)."""

import hashlib
import io
import uuid

import pytest
from PIL import Image
from spesometro_web.volantini.caricamento import (
    FORMATO_IMMAGINI,
    FORMATO_PDF,
    FileCaricato,
    Rifiuto,
    VolantinoCaricato,
    accetta,
    payload_preparazione,
)

U = uuid.UUID("11111111-2222-3333-4444-555555555555")
J = uuid.UUID("66666666-7777-8888-9999-000000000000")


def _immagine(formato: str = "PNG", colore: int = 10) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 60), (colore, 0, 0)).save(buffer, format=formato)
    return buffer.getvalue()


PDF = b"%PDF-1.4\n%finto\n"


def test_immagini_ordinate_per_nome_e_payload_con_un_percorso_per_pagina() -> None:
    a, b = FileCaricato("b.png", _immagine(colore=1)), FileCaricato("a.png", _immagine(colore=2))
    volantino = accetta([a, b])
    assert isinstance(volantino, VolantinoCaricato)
    assert volantino.formato == FORMATO_IMMAGINI
    assert [f.nome for f in volantino.file] == ["a.png", "b.png"]
    payload = payload_preparazione(volantino, U, J)
    assert payload == {
        "impronta": hashlib.sha256(
            (
                hashlib.sha256(b.contenuto).hexdigest() + hashlib.sha256(a.contenuto).hexdigest()
            ).encode()
        ).hexdigest(),
        "formato": "immagini",
        "pdf": None,
        "pagine": [f"{U}/{J}/pagina-001", f"{U}/{J}/pagina-002"],
    }


def test_un_pdf_ha_il_suo_percorso_e_per_impronta_lo_sha256_del_file() -> None:
    volantino = accetta([FileCaricato("v.pdf", PDF)])
    assert isinstance(volantino, VolantinoCaricato)
    assert volantino.formato == FORMATO_PDF
    assert payload_preparazione(volantino, U, J) == {
        "impronta": hashlib.sha256(PDF).hexdigest(),
        "formato": "pdf",
        "pdf": f"{U}/{J}/originale.pdf",
        "pagine": [],
    }


@pytest.mark.parametrize("formato", ["JPEG", "PNG", "WEBP"])
def test_jpeg_png_webp_accettati(formato: str) -> None:
    assert isinstance(accetta([FileCaricato("x", _immagine(formato))]), VolantinoCaricato)


def test_nessun_file_respinto() -> None:
    assert accetta([]) is Rifiuto.NESSUN_FILE


def test_pdf_oltre_25_mb_respinto() -> None:
    assert accetta([FileCaricato("v.pdf", PDF + b"0" * 25 * 1024 * 1024)]) is (
        Rifiuto.PDF_TROPPO_GRANDE
    )


def test_immagine_oltre_5_mb_respinta() -> None:
    grande = _immagine() + b"\0" * (5 * 1024 * 1024)
    assert accetta([FileCaricato("a.png", grande)]) is Rifiuto.IMMAGINE_TROPPO_GRANDE


def test_piu_di_60_immagini_respinte() -> None:
    pagina = _immagine()
    assert accetta([FileCaricato(f"{n}.png", pagina) for n in range(61)]) is Rifiuto.TROPPE_PAGINE
    assert isinstance(
        accetta([FileCaricato(f"{n}.png", pagina) for n in range(60)]), VolantinoCaricato
    )


def test_pdf_insieme_a_immagini_o_due_pdf_respinti() -> None:
    assert accetta([FileCaricato("v.pdf", PDF), FileCaricato("a.png", _immagine())]) is (
        Rifiuto.PDF_E_IMMAGINI
    )
    assert accetta([FileCaricato("v.pdf", PDF), FileCaricato("w.pdf", PDF)]) is Rifiuto.PIU_PDF


@pytest.mark.parametrize("contenuto", [b"testo qualsiasi", _immagine("GIF"), _immagine("BMP")])
def test_formato_non_accettato_dal_contenuto(contenuto: bytes) -> None:
    # L'estensione non conta: un GIF chiamato .png resta un GIF.
    assert accetta([FileCaricato("pagina.png", contenuto)]) is Rifiuto.FORMATO_NON_ACCETTATO


def test_immagini_numerate_in_ordine_naturale_dei_nomi() -> None:
    nomi = ["pag10.png", "pag2.png", "pag1.png", "Pag3.png"]
    volantino = accetta([FileCaricato(n, _immagine(colore=i)) for i, n in enumerate(nomi)])
    assert isinstance(volantino, VolantinoCaricato)
    assert [f.nome for f in volantino.file] == ["pag1.png", "pag2.png", "Pag3.png", "pag10.png"]
