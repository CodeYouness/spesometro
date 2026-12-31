"""Riduzione dell'immagine: seam pubblico `riduci_immagine` (byte in, byte JPEG + dimensioni out).

Le immagini sono generate al volo con Pillow: mai foto reali (ADR 0011).
"""

import io
import os
import struct
import warnings

import pytest
import spesometro_core.riduzione_immagine as modulo
from PIL import Image, ImageOps
from spesometro_core.riduzione_immagine import (
    LATO_MAX_PX,
    PESO_MAX_BYTE,
    PIXEL_MAX,
    PIXEL_MAX_DICHIARATI,
    PIXEL_MAX_WEBP,
    PIXEL_PER_INTERO,
    ErroreImmagine,
    riduci_immagine,
)


def _codifica(immagine: Image.Image, formato: str = "JPEG", **opzioni: object) -> bytes:
    buffer = io.BytesIO()
    immagine.save(buffer, format=formato, **opzioni)
    return buffer.getvalue()


def _apri(dati: bytes) -> Image.Image:
    return Image.open(io.BytesIO(dati))


def test_immagine_grande_ridotta_entro_i_limiti_con_proporzioni_mantenute() -> None:
    originale = _codifica(Image.new("RGB", (4000, 3000), (200, 30, 30)))

    risultato = riduci_immagine(originale)

    assert (risultato.larghezza, risultato.altezza) == (LATO_MAX_PX, 1155)
    assert len(risultato.jpeg) <= PESO_MAX_BYTE
    immagine = _apri(risultato.jpeg)
    assert immagine.size == (risultato.larghezza, risultato.altezza)


def test_immagine_piccola_non_viene_ingrandita() -> None:
    risultato = riduci_immagine(_codifica(Image.new("RGB", (300, 200), (10, 10, 10))))

    assert (risultato.larghezza, risultato.altezza) == (300, 200)


def test_ingresso_webp_e_uscita_sempre_jpeg() -> None:
    originale = _codifica(Image.new("RGB", (800, 600), (0, 120, 0)), "WEBP")

    risultato = riduci_immagine(originale)

    assert _apri(risultato.jpeg).format == "JPEG"


def test_png_con_trasparenza_appiattito_su_bianco() -> None:
    originale = _codifica(Image.new("RGBA", (100, 100), (255, 0, 0, 0)), "PNG")

    risultato = riduci_immagine(originale)

    immagine = _apri(risultato.jpeg)
    assert immagine.mode == "RGB"
    r, g, b = immagine.getpixel((50, 50))
    assert min(r, g, b) >= 250


def test_modalita_non_compatibile_con_jpeg_convertita() -> None:
    originale = _codifica(Image.new("P", (50, 50), 3), "PNG")

    assert _apri(riduci_immagine(originale).jpeg).format == "JPEG"


def test_orientamento_exif_applicato() -> None:
    sorgente = Image.new("RGB", (400, 200), (255, 255, 255))
    exif = Image.Exif()
    exif[0x0112] = 6  # ruotata di 90 gradi in senso orario alla visualizzazione
    originale = _codifica(sorgente, exif=exif)

    risultato = riduci_immagine(originale)

    assert (risultato.larghezza, risultato.altezza) == (200, 400)
    assert _apri(risultato.jpeg).size == (200, 400)


def test_nessun_metadato_in_uscita_gps_compreso() -> None:
    exif = Image.Exif()
    exif[0x010F] = "MarcaTelefono"
    exif[0x0132] = "2026:11:26 10:00:00"
    exif.get_ifd(0x8825)[1] = "N"  # GPSLatitudeRef
    originale = _codifica(Image.new("RGB", (200, 200), (9, 9, 9)), exif=exif)
    assert len(_apri(originale).getexif()) > 0  # il sorgente li ha davvero

    jpeg = riduci_immagine(originale).jpeg
    uscita = _apri(jpeg)

    assert len(uscita.getexif()) == 0
    assert b"Exif" not in jpeg[:64]
    assert b"MarcaTelefono" not in jpeg
    assert "exif" not in uscita.info


def test_immagine_rumorosa_costringe_a_ridurre_i_pixel_oltre_la_qualita_minima() -> None:
    rumore = Image.frombytes("RGB", (3000, 3000), os.urandom(3000 * 3000 * 3))
    originale = _codifica(rumore, "PNG")

    risultato = riduci_immagine(originale)

    assert len(risultato.jpeg) <= PESO_MAX_BYTE
    assert max(risultato.larghezza, risultato.altezza) < LATO_MAX_PX
    assert risultato.larghezza == risultato.altezza  # proporzioni mantenute
    assert _apri(risultato.jpeg).size == (risultato.larghezza, risultato.altezza)


def test_file_non_immagine_da_errore_di_dominio() -> None:
    with pytest.raises(ErroreImmagine, match="non è un'immagine"):
        riduci_immagine(b"questo non e' un file immagine")


def test_immagine_troncata_da_errore_di_dominio() -> None:
    rumore = Image.frombytes("RGB", (200, 200), os.urandom(200 * 200 * 3))
    intero = _codifica(rumore, "PNG")

    with pytest.raises(ErroreImmagine, match="corrotta o troncata"):
        riduci_immagine(intero[: len(intero) // 2])


def test_formato_non_ammesso_da_errore_di_dominio() -> None:
    gif = _codifica(Image.new("RGB", (20, 20)), "GIF")

    with pytest.raises(ErroreImmagine, match="formato non ammesso"):
        riduci_immagine(gif)


@pytest.mark.parametrize("lato", [6000, 8000, 10000])  # 36, 64 e 100 Mpx: tutti oltre
def test_numero_di_pixel_abnorme_da_errore_di_dominio_senza_warning(lato: int) -> None:
    # PNG a un solo colore: pesa pochi KB ma dichiara molti più pixel del consentito. Pillow, da
    # solo, avviserebbe (DecompressionBombWarning) o solleverebbe un suo errore: qui nessuno.
    enorme = _codifica(Image.new("1", (lato, lato)), "PNG")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ErroreImmagine) as errore:
            riduci_immagine(enorme)

    assert str(errore.value) == f"immagine con troppi pixel (massimo {PIXEL_PER_INTERO})"


def test_jpeg_cmyk_in_ingresso_da_jpeg_rgb_valido() -> None:
    originale = _codifica(Image.new("CMYK", (300, 200), (0, 255, 255, 0)), "JPEG")
    assert _apri(originale).mode == "CMYK"

    risultato = riduci_immagine(originale)

    immagine = _apri(risultato.jpeg)
    assert immagine.format == "JPEG"
    assert immagine.mode == "RGB"
    assert immagine.size == (300, 200)


def test_webp_animato_da_una_sola_immagine_dal_primo_fotogramma() -> None:
    primo = Image.new("RGB", (120, 80), (255, 0, 0))
    secondo = Image.new("RGB", (120, 80), (0, 0, 255))
    originale = _codifica(primo, "WEBP", save_all=True, append_images=[secondo], duration=100)
    assert getattr(_apri(originale), "n_frames", 1) == 2

    risultato = riduci_immagine(originale)

    immagine = _apri(risultato.jpeg)
    assert getattr(immagine, "n_frames", 1) == 1
    r, _, b = immagine.getpixel((60, 40))
    assert r > 200
    assert b < 60


# --- Foto normali: l'uscita non cambia (S5-13) ------------------------------------------------


def _foto(larghezza: int, altezza: int, **opzioni: object) -> bytes:
    """Un JPEG con particolari a ogni scala, delle dimensioni di una foto da telefono."""
    grana = Image.effect_noise((larghezza // 16, altezza // 16), 40).resize((larghezza, altezza))
    return _codifica(grana.convert("RGB"), quality=80, **opzioni)


def _ruotata() -> Image.Exif:
    exif = Image.Exif()
    exif[0x0112] = 6
    return exif


@pytest.mark.parametrize("opzioni", [{}, {"exif": _ruotata()}], ids=["dritta", "ruotata"])
def test_una_foto_da_12_mpx_e_decodificata_per_intero(opzioni: dict[str, object]) -> None:
    foto = _foto(4032, 3024, **opzioni)
    attesa = ImageOps.exif_transpose(_apri(foto)).convert("RGB")
    attesa.thumbnail((LATO_MAX_PX, LATO_MAX_PX))

    risultato = riduci_immagine(foto)

    assert {risultato.larghezza, risultato.altezza} == {1540, 1155}
    assert risultato.jpeg == _codifica(attesa, quality=85)


def test_uno_screenshot_opaco_con_canale_alfa_da_la_stessa_immagine_di_uno_senza() -> None:
    immagine = _apri(_foto(1500, 3000))

    senza = riduci_immagine(_codifica(immagine, "PNG"))
    con = riduci_immagine(_codifica(immagine.convert("RGBA"), "PNG"))

    assert con == senza


def test_oltre_il_limite_di_pillow_lo_stesso_errore_di_dominio_senza_warning() -> None:
    enorme = _codifica(Image.new("1", (20000, 20000)), "PNG")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ErroreImmagine, match="troppi pixel"):
            riduci_immagine(enorme)


# --- Foto grandi: conta ciò che si decodifica (S5-13) -----------------------------------------


@pytest.mark.parametrize("misure", [(8000, 6000), (12000, 9000)], ids=["48 Mpx", "108 Mpx"])
def test_un_jpeg_grande_si_decodifica_gia_ridotto(misure: tuple[int, int]) -> None:
    risultato = riduci_immagine(_codifica(Image.new("RGB", misure, (200, 30, 30))))

    assert (risultato.larghezza, risultato.altezza) == (1540, 1155)


def test_un_jpeg_che_resta_oltre_il_tetto_anche_ridotto_e_respinto() -> None:
    # Lungo e stretto: il lato corto non permette alcuna riduzione in decodifica.
    lungo = _codifica(Image.new("L", (1600, 40_000)))

    with pytest.raises(ErroreImmagine) as errore:
        riduci_immagine(lungo)

    assert str(errore.value) == f"immagine con troppi pixel (massimo {PIXEL_MAX})"


def _rifiuto(dati: bytes) -> str:
    with pytest.raises(ErroreImmagine) as errore:
        riduci_immagine(dati)
    return str(errore.value)


def _un_componente_per_passata(larghezza: int, altezza: int) -> bytes:
    """Un JPEG non progressivo con Y, Cb e Cr in tre passate distinte: Pillow non lo scrive, e
    si compone dai segmenti di tre volte lo stesso JPEG in grigio."""
    grigio = _codifica(Image.new("L", (larghezza, altezza), 128))
    tabelle, posizione = b"", 2
    while grigio[posizione + 1] != 0xDA:
        fine = posizione + 2 + struct.unpack(">H", grigio[posizione + 2 : posizione + 4])[0]
        if grigio[posizione + 1] in (0xDB, 0xC4):  # quantizzazione e Huffman
            tabelle += grigio[posizione:fine]
        posizione = fine
    dati = grigio[posizione + 10 : -2]  # dopo l'intestazione della passata, senza la fine
    componenti = b"".join(bytes([c, 0x11, 0]) for c in (1, 2, 3))
    testata = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, altezza, larghezza, 3) + componenti
    passate = b"".join(
        b"\xff\xda" + struct.pack(">H", 8) + bytes([1, c, 0, 0, 63, 0]) + dati for c in (1, 2, 3)
    )
    return b"\xff\xd8" + tabelle + testata + passate + b"\xff\xd9"


def test_un_jpeg_progressivo_ha_il_tetto_dei_formati_che_si_decodificano_interi() -> None:
    # In memoria sta intero anche quando il risultato è ridotto: contano i pixel dichiarati.
    progressivo = _codifica(Image.new("RGB", (8000, 6000)), progressive=True)

    assert _rifiuto(progressivo) == f"immagine con troppi pixel (massimo {PIXEL_PER_INTERO})"


def test_un_jpeg_in_piu_passate_vale_come_un_progressivo() -> None:
    piccolo = _un_componente_per_passata(320, 200)
    assert "progressive" not in _apri(piccolo).info
    assert riduci_immagine(piccolo).larghezza == 320  # si legge

    grande = _un_componente_per_passata(8000, 6000)
    assert _rifiuto(grande) == f"immagine con troppi pixel (massimo {PIXEL_PER_INTERO})"


def test_un_jpeg_progressivo_nei_limiti_si_legge() -> None:
    foto = _codifica(Image.new("RGB", (4032, 3024), (200, 30, 30)), progressive=True)

    risultato = riduci_immagine(foto)

    assert (risultato.larghezza, risultato.altezza) == (1540, 1155)


@pytest.mark.parametrize("misure", [(5712, 4284), (4284, 5712)])
def test_un_jpeg_da_24_mpx_si_decodifica_gia_ridotto(
    monkeypatch: pytest.MonkeyPatch, misure: tuple[int, int]
) -> None:
    decodificate: list[tuple[int, int]] = []
    originale = modulo._riducibile

    def spia(immagine: Image.Image) -> Image.Image:
        decodificate.append(immagine.size)
        return originale(immagine)

    monkeypatch.setattr(modulo, "_riducibile", spia)

    risultato = riduci_immagine(_codifica(Image.new("RGB", misure)))

    assert decodificate == [(misure[0] // 2, misure[1] // 2)]
    assert max(risultato.larghezza, risultato.altezza) == 1540


def test_un_jpeg_ha_un_tetto_anche_sui_pixel_dichiarati() -> None:
    enorme = _codifica(Image.new("L", (13_000, 12_000)))  # 156 Mpx

    assert _rifiuto(enorme) == f"immagine con troppi pixel (massimo {PIXEL_MAX_DICHIARATI})"


@pytest.mark.parametrize("modo", ["CMYK", "L"])
def test_un_jpeg_da_48_mpx_si_riduce_in_ogni_modalita(modo: str) -> None:
    risultato = riduci_immagine(_codifica(Image.new(modo, (8000, 6000))))

    assert (risultato.larghezza, risultato.altezza) == (1540, 1155)
    assert _apri(risultato.jpeg).mode == "RGB"


def test_un_webp_oltre_il_tetto_e_respinto() -> None:
    webp = _codifica(Image.new("RGB", (4200, 3000)), "WEBP", method=0)  # 12,6 Mpx

    assert _rifiuto(webp) == f"immagine con troppi pixel (massimo {PIXEL_MAX_WEBP})"


def test_un_webp_da_12_mpx_si_legge() -> None:
    risultato = riduci_immagine(_codifica(Image.new("RGB", (4032, 3024)), "WEBP", method=0))

    assert (risultato.larghezza, risultato.altezza) == (1540, 1155)


def _a_quadretti(modo: str) -> Image.Image:
    """Quadretti bianchi e neri di un pixel: ridotti bene danno un grigio uniforme."""
    immagine = Image.new("L", (3080, 3080))
    immagine.putdata([255 * ((x + y) % 2) for y in range(3080) for x in range(3080)])
    return immagine.convert(modo)


@pytest.mark.parametrize("modo", ["1", "P", "L"])
def test_ogni_modalita_si_riduce_mediando_i_pixel(modo: str) -> None:
    risultato = riduci_immagine(_codifica(_a_quadretti(modo), "PNG"))

    minimo, massimo = _apri(risultato.jpeg).convert("L").crop((20, 20, 1500, 1500)).getextrema()
    assert 100 < minimo <= massimo < 155


@pytest.mark.parametrize("modo", ["RGBA", "LA"])
def test_il_colore_dei_pixel_trasparenti_non_sporca_i_bordi(modo: str) -> None:
    # Metà pixel neri ma del tutto trasparenti, metà bianchi: su bianco è tutto bianco.
    opaco = _a_quadretti("L")
    immagine = Image.merge("LA", (opaco, opaco)).convert(modo)

    risultato = riduci_immagine(_codifica(immagine, "PNG"))

    minimo, _ = _apri(risultato.jpeg).convert("L").getextrema()
    assert minimo >= 250
