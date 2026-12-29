"""Caricamento dei volantini: file accettati, ordine, impronta e payload (puri, in CI)."""

import hashlib
import io
import uuid
from collections.abc import AsyncIterator

import pytest
from PIL import Image
from spesometro_web.volantini.caricamento import (
    CARICAMENTO_MASSIMO_BYTE,
    FORMATO_IMMAGINI,
    FORMATO_PDF,
    IMMAGINE_MASSIMA_BYTE,
    FileCaricato,
    Rifiuto,
    VolantinoCaricato,
    accetta,
    leggi_volantino,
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


# --- Limiti prima della lettura (S5-13) -------------------------------------------------------


class _InArrivo:
    """Un file ricevuto: dice quanto pesa e ricorda se qualcuno lo ha letto."""

    def __init__(self, contenuto: bytes = b"", *, nome: str = "p.png", byte: int | None = None):
        self.name = nome
        self._contenuto = contenuto
        self._byte = len(contenuto) if byte is None else byte
        self.letto = False

    def size(self) -> int:
        return self._byte

    async def read(self) -> bytes:
        self.letto = True
        return self._contenuto

    async def iterate(self, *, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
        for inizio in range(0, len(self._contenuto), chunk_size):
            yield self._contenuto[inizio : inizio + chunk_size]


@pytest.mark.parametrize(
    ("file", "rifiuto"),
    [
        ([_InArrivo(byte=10) for _ in range(61)], Rifiuto.TROPPE_PAGINE),
        ([_InArrivo(byte=25 * 1024 * 1024 + 1)], Rifiuto.PDF_TROPPO_GRANDE),
        (
            [_InArrivo(byte=CARICAMENTO_MASSIMO_BYTE // 10 + 1) for _ in range(10)],
            Rifiuto.TROPPO_GRANDE_IN_TUTTO,
        ),
    ],
    ids=["numero", "file", "somma"],
)
async def test_numero_e_dimensioni_si_controllano_senza_leggere_i_file(
    file: list[_InArrivo], rifiuto: Rifiuto
) -> None:
    assert await leggi_volantino(file) is rifiuto
    assert not any(f.letto for f in file)


@pytest.mark.parametrize("contenuto", [_immagine(), b"testo", b""])
async def test_oltre_il_limite_delle_immagini_si_legge_per_intero_solo_un_pdf(
    contenuto: bytes,
) -> None:
    grande = _InArrivo(contenuto, byte=IMMAGINE_MASSIMA_BYTE + 1)

    assert await leggi_volantino([grande]) is Rifiuto.IMMAGINE_TROPPO_GRANDE
    assert not grande.letto


@pytest.mark.parametrize("prima", [b"", b"\r\n "], ids=["subito", "dopo spazi"])
async def test_un_pdf_oltre_il_limite_delle_immagini_si_legge(prima: bytes) -> None:
    volantino = await leggi_volantino(
        [_InArrivo(prima + PDF, nome="v.pdf", byte=IMMAGINE_MASSIMA_BYTE + 1)]
    )

    assert isinstance(volantino, VolantinoCaricato)
    assert volantino.formato == FORMATO_PDF


async def test_la_lettura_si_ferma_al_primo_file_respinto() -> None:
    file = [_InArrivo(_immagine()), _InArrivo(b"testo"), _InArrivo(_immagine())]

    assert await leggi_volantino(file) is Rifiuto.FORMATO_NON_ACCETTATO
    assert [f.letto for f in file] == [True, True, False]


async def test_i_file_nei_limiti_diventano_un_volantino_nell_ordine_dei_nomi() -> None:
    file = [_InArrivo(_immagine(colore=1), nome="2.png"), _InArrivo(_immagine(), nome="1.png")]

    volantino = await leggi_volantino(file)

    assert isinstance(volantino, VolantinoCaricato)
    assert [f.nome for f in volantino.file] == ["1.png", "2.png"]


async def test_nessun_file_ricevuto_e_un_rifiuto() -> None:
    assert await leggi_volantino([]) is Rifiuto.NESSUN_FILE
