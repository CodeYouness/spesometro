"""Rasterizzazione del PDF di un volantino in pagine JPEG (spec del salvataggio dei volantini).

`pypdfium2` (PDFium, BSD/Apache): lato lungo `LATO_MAX_PX`, JPEG. Sincrona e CPU-bound: chi la
usa da codice asincrono la chiama con `asyncio.to_thread` (mai `run.cpu_bound`, CLAUDE.md). Il
numero di pagine si controlla prima di disegnarle: oltre il tetto il volantino è respinto, senza
troncamento. La riduzione per il modello resta `riduci_immagine`, dentro l'estrazione.
"""

import io

import pypdfium2 as pdfium

from spesometro_core.riduzione_immagine import LATO_MAX_PX
from spesometro_core.testata_volantino import PAGINE_MASSIME

QUALITA_JPEG = 85


class ErrorePdf(Exception):
    """Il file non si legge come PDF (corrotto, cifrato, vuoto) o ha una pagina senza dimensioni.
    Il messaggio è per l'utente."""


class TroppePagine(Exception):
    """Il PDF ha più pagine del tetto: `pagine` dice quante."""

    def __init__(self, pagine: int, massimo: int = PAGINE_MASSIME) -> None:
        super().__init__(f"più di {massimo} pagine ({pagine})")
        self.pagine = pagine


def rasterizza_pdf(
    dati: bytes, *, lato_max: int = LATO_MAX_PX, pagine_massime: int = PAGINE_MASSIME
) -> list[bytes]:
    """Le pagine del PDF come JPEG, nell'ordine, col lato lungo di `lato_max` pixel."""
    try:
        documento = pdfium.PdfDocument(dati)
    except pdfium.PdfiumError as errore:
        raise ErrorePdf("PDF illeggibile") from errore
    try:
        numero = len(documento)
        if numero == 0:
            raise ErrorePdf("PDF senza pagine")
        if numero > pagine_massime:
            raise TroppePagine(numero, pagine_massime)
        return [_pagina(documento[i], lato_max) for i in range(numero)]
    finally:
        documento.close()


def _pagina(pagina: pdfium.PdfPage, lato_max: int) -> bytes:
    try:
        larghezza, altezza = pagina.get_size()  # in punti (1/72 di pollice)
        if min(larghezza, altezza) <= 0:
            raise ErrorePdf("pagina senza dimensioni")
        bitmap = pagina.render(scale=lato_max / max(larghezza, altezza))
        immagine = bitmap.to_pil().convert("RGB")
    finally:
        pagina.close()
    if max(immagine.size) > lato_max:  # l'arrotondamento di PDFium può dare un pixel in più
        immagine.thumbnail((lato_max, lato_max))
    buffer = io.BytesIO()
    immagine.save(buffer, format="JPEG", quality=QUALITA_JPEG)
    return buffer.getvalue()
