"""Riduzione dell'immagine: byte di una foto in ingresso, JPEG entro i limiti in uscita (ADR 0007).

Sempre ricodificata (anche se già nei limiti): prima l'orientamento EXIF, poi nessun metadato
viene riportato in uscita. Nessun legame con upload o provider (lo fa il ticket 08).
"""

import io
import math
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

LATO_MAX_PX = 1540
PESO_MAX_BYTE = 400 * 1024
QUALITA_INIZIALE = 85
QUALITA_MINIMA = 60
PASSO_QUALITA = 5
PASSO_RIDUZIONE = 0.85
PIXEL_MAX = 50_000_000
SOVRAPPOSIZIONE_PX = 100
FETTE_MAX = 8
FORMATI_AMMESSI = frozenset({"JPEG", "PNG", "WEBP"})
_MESSAGGIO_TROPPI_PIXEL = f"immagine con troppi pixel (massimo {PIXEL_MAX})"


class ErroreImmagine(ValueError):
    """File non utilizzabile come immagine: il messaggio dice quale dei casi."""


class ErroreScontrinoTroppoLungo(ErroreImmagine):
    """Lo scontrino richiederebbe più di `FETTE_MAX` fette: va caricato in due parti."""


@dataclass(frozen=True)
class ImmagineRidotta:
    jpeg: bytes
    larghezza: int
    altezza: int


def riduci_immagine(dati: bytes) -> ImmagineRidotta:
    immagine = _carica(dati)
    immagine = ImageOps.exif_transpose(immagine)
    immagine = _in_rgb_su_bianco(immagine)
    immagine.thumbnail((LATO_MAX_PX, LATO_MAX_PX))  # mai ingrandisce
    return _codifica_entro_il_peso(immagine)


def fette_scontrino(dati: bytes) -> list[ImmagineRidotta]:
    """Scontrino lungo -> fette JPEG dall'alto in basso, sovrapposte di ~`SOVRAPPOSIZIONE_PX`.

    Larghezza portata a `LATO_MAX_PX` senza mai ingrandire; fette alte al più `LATO_MAX_PX`,
    con altezze uniformi. Oltre `FETTE_MAX` fette: `ErroreScontrinoTroppoLungo`.
    """
    immagine = _carica(dati)
    immagine = ImageOps.exif_transpose(immagine)
    immagine = _in_rgb_su_bianco(immagine)
    if immagine.width > LATO_MAX_PX:
        altezza = max(1, round(immagine.height * LATO_MAX_PX / immagine.width))
        immagine = immagine.resize((LATO_MAX_PX, altezza), Image.Resampling.LANCZOS)

    totale = immagine.height
    if totale <= LATO_MAX_PX:
        return [_codifica_entro_il_peso(immagine)]

    passo_massimo = LATO_MAX_PX - SOVRAPPOSIZIONE_PX
    numero = math.ceil((totale - SOVRAPPOSIZIONE_PX) / passo_massimo)
    if numero > FETTE_MAX:
        raise ErroreScontrinoTroppoLungo(
            f"scontrino troppo lungo (oltre {FETTE_MAX} fette): caricalo in due parti"
        )
    altezza_fetta = math.ceil((totale + (numero - 1) * SOVRAPPOSIZIONE_PX) / numero)
    fette = []
    for indice in range(numero):
        inizio = round(indice * (totale - altezza_fetta) / (numero - 1))
        ritaglio = immagine.crop((0, inizio, immagine.width, inizio + altezza_fetta))
        fette.append(_codifica_entro_il_peso(ritaglio))
    return fette


def _codifica_entro_il_peso(immagine: Image.Image) -> ImmagineRidotta:
    while True:
        for qualita in range(QUALITA_INIZIALE, QUALITA_MINIMA - 1, -PASSO_QUALITA):
            jpeg = _codifica(immagine, qualita)
            if len(jpeg) <= PESO_MAX_BYTE:
                return ImmagineRidotta(jpeg, *immagine.size)
        larghezza = max(1, int(immagine.width * PASSO_RIDUZIONE))
        altezza = max(1, int(immagine.height * PASSO_RIDUZIONE))
        immagine = immagine.resize((larghezza, altezza), Image.Resampling.LANCZOS)


def _carica(dati: bytes) -> Image.Image:
    # Pillow, di default, non tollera i file troncati: li segnala con OSError al caricamento.
    immagine = _apri(dati)
    if immagine.width * immagine.height > PIXEL_MAX:
        raise ErroreImmagine(_MESSAGGIO_TROPPI_PIXEL)
    try:
        immagine.load()
    except Image.DecompressionBombError as errore:
        raise ErroreImmagine(_MESSAGGIO_TROPPI_PIXEL) from errore
    except (OSError, SyntaxError, ValueError) as errore:
        raise ErroreImmagine("immagine corrotta o troncata") from errore
    return immagine


def formato_ammesso(dati: bytes) -> str | None:
    """Il formato tra `FORMATI_AMMESSI` riconosciuto dal contenuto, oppure `None`.

    Mai dal nome del file né dal content type dichiarato: decide l'intestazione dei byte. Non
    decodifica i pixel (lo fa l'estrazione). Un'immagine oltre il limite di pixel di Pillow non
    si può aprire e conta come non riconosciuta.
    """
    try:
        return _apri(dati).format
    except ErroreImmagine:
        return None


def _apri(dati: bytes) -> Image.Image:
    """Apre l'immagine leggendo l'intestazione e controlla che il formato sia ammesso.

    Il limite è `PIXEL_MAX`, non quello di Pillow: il suo DecompressionBombWarning (sopra
    ~89 Mpx) non deve uscire; oltre ~178 Mpx Pillow solleva un errore, stesso messaggio.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            immagine = Image.open(io.BytesIO(dati))
    except (UnidentifiedImageError, OSError) as errore:
        raise ErroreImmagine("il file non è un'immagine riconoscibile") from errore
    except Image.DecompressionBombError as errore:
        raise ErroreImmagine(_MESSAGGIO_TROPPI_PIXEL) from errore
    if immagine.format not in FORMATI_AMMESSI:
        raise ErroreImmagine(f"formato non ammesso: {immagine.format} (solo JPEG, PNG, WebP)")
    return immagine


def _codifica(immagine: Image.Image, qualita: int) -> bytes:
    buffer = io.BytesIO()
    immagine.save(buffer, format="JPEG", quality=qualita)
    return buffer.getvalue()


def _in_rgb_su_bianco(immagine: Image.Image) -> Image.Image:
    """Appiattisce le trasparenze su bianco e porta ogni modalità a RGB (compatibile con JPEG)."""
    if immagine.mode == "P" and "transparency" in immagine.info:
        immagine = immagine.convert("RGBA")
    if immagine.mode in ("RGBA", "LA"):
        immagine = immagine.convert("RGBA")
        fondo = Image.new("RGB", immagine.size, (255, 255, 255))
        fondo.paste(immagine, mask=immagine.getchannel("A"))
        return fondo
    return immagine.convert("RGB")
