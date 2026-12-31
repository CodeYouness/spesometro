"""Riduzione dell'immagine: byte di una foto in ingresso, JPEG entro i limiti in uscita (ADR 0007).

Sempre ricodificata (anche se già nei limiti): prima l'orientamento EXIF, poi nessun metadato
viene riportato in uscita. Nessun legame con upload o provider (lo fa il ticket 08).

Memoria (ADR 0044, 0047): oltre `PIXEL_DA_RIDURRE` un JPEG si decodifica già ridotto (1/2, 1/4,
1/8), mai sotto la misura che serve all'uscita: il tetto `PIXEL_MAX` vale sul risultato,
`PIXEL_MAX_DICHIARATI` su ciò che il file dichiara. Non possono, e oltre `PIXEL_PER_INTERO`
(`PIXEL_MAX_WEBP` per i WEBP) sono respinti, PNG, WEBP e i JPEG scritti in più passate (i
progressivi), che la libreria tiene interi in memoria anche quando il risultato è ridotto. Le
trasparenze si compongono su bianco dopo la riduzione, a immagine piccola.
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
PIXEL_MAX = 50_000_000  # JPEG, dopo la riduzione in decodifica
# JPEG, come dichiarati. La decodifica riduce al più a 1/8 per lato: oltre (8 * LATO_MAX_PX)²,
# circa 152 Mpx, non arriva più alla misura che serve.
PIXEL_MAX_DICHIARATI = 150_000_000
# Sopra, un JPEG in una passata si riduce in decodifica: la foto da 12 Mpx del telefono (12,19) no.
PIXEL_DA_RIDURRE = 13_000_000
PIXEL_PER_INTERO = 24_000_000  # tetto di PNG e JPEG in più passate
PIXEL_MAX_WEBP = 12_500_000  # a parità di pixel la sua decodifica chiede quasi il doppio di memoria
SOVRAPPOSIZIONE_PX = 100
FETTE_MAX = 8
FORMATI_AMMESSI = frozenset({"JPEG", "PNG", "WEBP"})
# Le marche HEIF che scrivono i telefoni (immagine singola, sequenza, contenitore generico).
_MARCHE_HEIC = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"})
# I valori EXIF che scambiano larghezza e altezza.
_ORIENTAMENTI_DI_LATO = frozenset({5, 6, 7, 8})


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
    immagine = _carica(dati, misura_minima=(LATO_MAX_PX, LATO_MAX_PX))
    immagine.thumbnail((LATO_MAX_PX, LATO_MAX_PX))  # mai ingrandisce
    return _codifica_entro_il_peso(_su_bianco(immagine))


def fette_scontrino(dati: bytes) -> list[ImmagineRidotta]:
    """Scontrino lungo -> fette JPEG dall'alto in basso, sovrapposte di ~`SOVRAPPOSIZIONE_PX`.

    Larghezza portata a `LATO_MAX_PX` senza mai ingrandire; fette alte al più `LATO_MAX_PX`,
    con altezze uniformi. Oltre `FETTE_MAX` fette: `ErroreScontrinoTroppoLungo`.
    """
    # Qui conta solo la larghezza: l'altezza si taglia a fette.
    immagine = _carica(dati, misura_minima=(LATO_MAX_PX, 1))
    if immagine.width > LATO_MAX_PX:
        altezza = max(1, round(immagine.height * LATO_MAX_PX / immagine.width))
        immagine = immagine.resize((LATO_MAX_PX, altezza), Image.Resampling.LANCZOS)
    immagine = _su_bianco(immagine)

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


def _carica(dati: bytes, *, misura_minima: tuple[int, int]) -> Image.Image:
    """L'immagine dritta e pronta da ridurre: RGB, oppure RGBA o LA se ha trasparenze.
    `misura_minima`: larghezza e altezza, viste da dritta, che la decodifica deve lasciare."""
    # Pillow, di default, non tollera i file troncati: li segnala con OSError al caricamento.
    immagine = _apri(dati)
    massimo = PIXEL_MAX_WEBP if immagine.format == "WEBP" else PIXEL_PER_INTERO
    dichiarati = immagine.width * immagine.height
    if dichiarati > PIXEL_DA_RIDURRE and _in_una_passata(immagine, dati):
        if dichiarati > PIXEL_MAX_DICHIARATI:
            raise _troppi_pixel(PIXEL_MAX_DICHIARATI)
        massimo = PIXEL_MAX
        di_lato = immagine.getexif().get(0x0112) in _ORIENTAMENTI_DI_LATO
        larghezza, altezza = misura_minima
        immagine.draft("RGB", (altezza, larghezza) if di_lato else misura_minima)
    if immagine.width * immagine.height > massimo:
        raise _troppi_pixel(massimo)
    try:
        immagine.load()
    except Image.DecompressionBombError as errore:
        raise _troppi_pixel(massimo) from errore
    except (OSError, SyntaxError, ValueError) as errore:
        raise ErroreImmagine("immagine corrotta o troncata") from errore
    # Un nome solo: ogni passaggio libera l'immagine intera di prima.
    immagine = ImageOps.exif_transpose(immagine)
    return _riducibile(immagine)


def _in_una_passata(immagine: Image.Image, dati: bytes) -> bool:
    """Se è un JPEG che si decodifica una riga di blocchi alla volta: non progressivo, e con
    tutti i componenti nella prima passata (il criterio di libjpeg). Pillow, aperto il file, si
    ferma subito dopo l'intestazione di quella passata. Nel dubbio risponde di no."""
    if immagine.format != "JPEG" or immagine.info.get("progressive"):
        return False
    componenti = immagine.layers  # type: ignore[attr-defined]
    lunghezza = 6 + 2 * componenti
    inizio = immagine.fp.tell() - 2 - lunghezza
    return dati[inizio : inizio + 5] == bytes([0xFF, 0xDA, 0, lunghezza, componenti])


def _troppi_pixel(massimo: int) -> ErroreImmagine:
    return ErroreImmagine(f"immagine con troppi pixel (massimo {massimo})")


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


def e_heic(dati: bytes) -> bool:
    """Se il file è una foto HEIC, dall'intestazione: qui non si legge, ma si può dirlo."""
    return dati[4:8] == b"ftyp" and dati[8:12] in _MARCHE_HEIC


def _apri(dati: bytes) -> Image.Image:
    """Apre l'immagine leggendo l'intestazione e controlla che il formato sia ammesso.

    Il limite è quello di `_carica`, non quello di Pillow: il suo DecompressionBombWarning (sopra
    ~89 Mpx) non deve uscire; oltre ~178 Mpx Pillow solleva un errore, stesso messaggio.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            immagine = Image.open(io.BytesIO(dati))
    except (UnidentifiedImageError, OSError) as errore:
        raise ErroreImmagine("il file non è un'immagine riconoscibile") from errore
    except Image.DecompressionBombError as errore:
        raise _troppi_pixel(PIXEL_MAX_DICHIARATI) from errore
    if immagine.format not in FORMATI_AMMESSI:
        raise ErroreImmagine(f"formato non ammesso: {immagine.format} (solo JPEG, PNG, WebP)")
    return immagine


def _codifica(immagine: Image.Image, qualita: int) -> bytes:
    buffer = io.BytesIO()
    immagine.save(buffer, format="JPEG", quality=qualita)
    return buffer.getvalue()


def _riducibile(immagine: Image.Image) -> Image.Image:
    """Una modalità che Pillow riduce mediando i pixel: con la tavolozza o a un bit prenderebbe
    il pixel più vicino, e il testo si rovinerebbe. RGBA e LA restano: la riduzione pesa già il
    colore con la trasparenza."""
    if immagine.mode == "P" and "transparency" in immagine.info:
        return immagine.convert("RGBA")
    if immagine.mode in ("RGBA", "LA"):
        return immagine
    return immagine.convert("RGB")


def _su_bianco(immagine: Image.Image) -> Image.Image:
    """Le trasparenze appiattite su bianco: RGB, compatibile con JPEG."""
    if immagine.mode not in ("RGBA", "LA"):
        return immagine
    immagine = immagine.convert("RGBA")
    fondo = Image.new("RGB", immagine.size, (255, 255, 255))
    fondo.paste(immagine, mask=immagine.getchannel("A"))
    return fondo
