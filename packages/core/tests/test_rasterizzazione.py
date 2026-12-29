"""Rasterizzazione dei PDF dei volantini: PDF sintetici generati qui (ADR 0011)."""

import io

import pypdfium2 as pdfium
import pytest
from PIL import Image
from spesometro_core.rasterizzazione import ErrorePdf, TroppePagine, rasterizza_pdf


def _pdf(pagine: int, dimensioni: tuple[int, int] = (300, 420)) -> bytes:
    immagini = [Image.new("RGB", dimensioni, (n * 20 % 255, 100, 200)) for n in range(pagine)]
    buffer = io.BytesIO()
    immagini[0].save(buffer, format="PDF", save_all=True, append_images=immagini[1:])
    return buffer.getvalue()


def test_tre_pagine_diventano_tre_jpeg_col_lato_lungo_di_1540_px() -> None:
    pagine = rasterizza_pdf(_pdf(3))
    assert len(pagine) == 3
    for jpeg in pagine:
        with Image.open(io.BytesIO(jpeg)) as immagine:
            assert immagine.format == "JPEG"
            assert max(immagine.size) == 1540
            assert immagine.size[1] > immagine.size[0]  # verticale come la pagina


def test_pagina_orizzontale_ha_il_lato_lungo_in_larghezza() -> None:
    [jpeg] = rasterizza_pdf(_pdf(1, (600, 300)))
    with Image.open(io.BytesIO(jpeg)) as immagine:
        assert immagine.size[0] == 1540


def test_oltre_il_tetto_respinto_senza_disegnare() -> None:
    with pytest.raises(TroppePagine) as errore:
        rasterizza_pdf(_pdf(4), pagine_massime=3)
    assert errore.value.pagine == 4


def test_file_che_non_e_un_pdf_e_errore_pdf() -> None:
    with pytest.raises(ErrorePdf):
        rasterizza_pdf(b"%PDF-1.4\nnon proprio un pdf")


def test_pagina_senza_dimensioni_e_errore_pdf() -> None:
    documento = pdfium.PdfDocument.new()
    pagina = documento.new_page(200, 300)
    pagina.set_cropbox(500, 500, 600, 600)  # fuori dalla pagina: non resta nulla da disegnare
    buffer = io.BytesIO()
    documento.save(buffer)

    with pytest.raises(ErrorePdf, match="senza dimensioni"):
        rasterizza_pdf(buffer.getvalue())
