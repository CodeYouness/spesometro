"""Fette dello scontrino: seam pubblico `fette_scontrino` (byte in, fette JPEG ordinate out).

Le immagini sono generate al volo con Pillow: mai foto reali (ADR 0011).
"""

import io
import os

import pytest
from PIL import Image, ImageOps
from spesometro_core.riduzione_immagine import (
    FETTE_MAX,
    LATO_MAX_PX,
    PESO_MAX_BYTE,
    SOVRAPPOSIZIONE_PX,
    ErroreImmagine,
    ErroreScontrinoTroppoLungo,
    fette_scontrino,
)


def _codifica(immagine: Image.Image, formato: str = "PNG", **opzioni: object) -> bytes:
    buffer = io.BytesIO()
    immagine.save(buffer, format=formato, **opzioni)
    return buffer.getvalue()


def _apri(dati: bytes) -> Image.Image:
    return Image.open(io.BytesIO(dati))


def _scontrino_a_righe(larghezza: int, altezza: int) -> bytes:
    """Ogni riga di pixel ha un colore che dipende dalla sua posizione verticale."""
    immagine = Image.new("RGB", (larghezza, altezza))
    for y in range(altezza):
        immagine.paste((y % 256, (y // 256) % 256, 7), (0, y, larghezza, y + 1))
    return _codifica(immagine)


def test_scontrino_basso_resta_una_fetta_sola() -> None:
    fette = fette_scontrino(_codifica(Image.new("RGB", (800, 1540), (250, 250, 250))))

    assert len(fette) == 1
    assert (fette[0].larghezza, fette[0].altezza) == (800, 1540)
    assert _apri(fette[0].jpeg).format == "JPEG"


@pytest.mark.parametrize(
    ("altezza", "attese"),
    [
        (1541, 2),
        (2980, 2),  # 2 * 1540 - 100 = 2980: ci sta esatto
        (2981, 3),
        (6700, 5),
        (8858, 7),
        (11620, 8),  # 8 * 1540 - 7 * 100: il massimo
    ],
)
def test_numero_di_fette_atteso_per_altezze_note(altezza: int, attese: int) -> None:
    fette = fette_scontrino(_codifica(Image.new("RGB", (600, altezza), (255, 255, 255))))

    assert len(fette) == attese


def test_oltre_il_massimo_errore_tipizzato_scontrino_troppo_lungo() -> None:
    troppo_lungo = _codifica(Image.new("RGB", (600, 11621), (255, 255, 255)))

    with pytest.raises(ErroreScontrinoTroppoLungo, match="due parti"):
        fette_scontrino(troppo_lungo)

    assert FETTE_MAX == 8
    assert issubclass(ErroreScontrinoTroppoLungo, ErroreImmagine)


def test_larghezza_ridotta_prima_di_contare_le_fette() -> None:
    # 2310 x 9000 -> 1540 x 6000 dopo la riduzione di larghezza: 5 fette, non troppo lungo.
    fette = fette_scontrino(_codifica(Image.new("RGB", (2310, 9000), (255, 255, 255))))

    assert len(fette) == 5
    assert all(f.larghezza == LATO_MAX_PX for f in fette)


def test_fette_in_ordine_con_sovrapposizione_di_circa_100_px() -> None:
    altezza = 6700
    fette = fette_scontrino(_scontrino_a_righe(300, altezza))
    immagini = [_apri(f.jpeg) for f in fette]

    # Il verde della riga y vale y // 256: la prima riga di ogni fetta cresce con l'indice.
    inizi = [immagine.getpixel((150, 0))[1] for immagine in immagini]
    assert inizi == sorted(inizi)
    assert inizi[0] == 0
    assert inizi[-1] > 0

    # Sovrapposizione: altezza fetta - passo tra inizi ~ 100.
    altezze = [f.altezza for f in fette]
    passo_totale = sum(altezze) - altezza
    sovrapposizione_media = passo_totale / (len(fette) - 1)
    assert SOVRAPPOSIZIONE_PX - 2 <= sovrapposizione_media <= SOVRAPPOSIZIONE_PX + 2
    # Ultima riga della fetta i e prime righe della fetta i+1 mostrano lo stesso contenuto.
    for prima, dopo in zip(immagini, immagini[1:], strict=False):
        riga_prima = prima.getpixel((150, prima.height - 1))
        # tra le prime ~104 righe della successiva c'e' una riga di colore vicino
        assert any(
            sum(abs(a - b) for a, b in zip(riga_prima, dopo.getpixel((150, y)), strict=True)) < 30
            for y in range(SOVRAPPOSIZIONE_PX + 6)
        )


def test_altezze_uniformi_senza_ultima_fetta_minuscola() -> None:
    # 1641 px: con tagli "a 1540" l'ultima fetta sarebbe di ~200 px.
    fette = fette_scontrino(_codifica(Image.new("RGB", (400, 1641), (255, 255, 255))))

    altezze = [f.altezza for f in fette]
    assert len(fette) == 2
    assert max(altezze) - min(altezze) <= 1
    assert min(altezze) > 800


def test_ogni_fetta_entro_i_limiti_di_lato_e_peso() -> None:
    rumore = Image.frombytes("RGB", (1500, 4000), os.urandom(1500 * 4000 * 3))

    fette = fette_scontrino(_codifica(rumore))

    assert len(fette) >= 3
    for fetta in fette:
        assert len(fetta.jpeg) <= PESO_MAX_BYTE
        assert max(fetta.larghezza, fetta.altezza) <= LATO_MAX_PX
        assert _apri(fetta.jpeg).size == (fetta.larghezza, fetta.altezza)


def test_immagine_stretta_non_viene_ingrandita() -> None:
    fette = fette_scontrino(_codifica(Image.new("RGB", (200, 5000), (255, 255, 255))))

    assert len(fette) == 4
    assert all(f.larghezza == 200 for f in fette)


def test_nessun_metadato_in_uscita_e_orientamento_exif_applicato() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # ruotata di 90 gradi in senso orario alla visualizzazione
    exif[0x010F] = "MarcaTelefono"
    originale = _codifica(Image.new("RGB", (1500, 200), (255, 255, 255)), "JPEG", exif=exif)

    fette = fette_scontrino(originale)

    assert len(fette) == 1
    assert (fette[0].larghezza, fette[0].altezza) == (200, 1500)  # 1500 x 200 ruotato
    uscita = _apri(fette[0].jpeg)
    assert len(uscita.getexif()) == 0
    assert b"MarcaTelefono" not in fette[0].jpeg


def test_file_non_immagine_da_errore_gia_esistente() -> None:
    with pytest.raises(ErroreImmagine, match="non è un'immagine"):
        fette_scontrino(b"questo non e' un file immagine")


# --- Foto da telefono: decodificate quanto serve alla larghezza (S5-13) -----------------------


def _foto(larghezza: int, altezza: int, orientamento: int = 1) -> bytes:
    grana = Image.effect_noise((larghezza // 16, altezza // 16), 40).resize((larghezza, altezza))
    exif = Image.Exif()
    exif[0x0112] = orientamento
    return _codifica(grana.convert("RGB"), "JPEG", quality=80, exif=exif)


@pytest.mark.parametrize("orientamento", [1, 6], ids=["dritta", "ruotata"])
def test_una_foto_da_12_mpx_e_decodificata_per_intero(orientamento: int) -> None:
    # Il telefono salva la foto in orizzontale e scrive la rotazione nell'EXIF.
    foto = _foto(4032, 3024, orientamento)
    attesa = ImageOps.exif_transpose(_apri(foto)).convert("RGB")
    altezza = round(attesa.height * LATO_MAX_PX / attesa.width)
    attesa = attesa.resize((LATO_MAX_PX, altezza), Image.Resampling.LANCZOS)

    fette = fette_scontrino(foto)

    assert {f.larghezza for f in fette} == {LATO_MAX_PX}
    prima = attesa.crop((0, 0, LATO_MAX_PX, fette[0].altezza))
    assert fette[0].jpeg == _codifica(prima, "JPEG", quality=85)


@pytest.mark.parametrize("orientamento", [1, 6], ids=["dritta", "ruotata"])
def test_una_foto_da_48_mpx_conserva_la_larghezza_piena(orientamento: int) -> None:
    misure = (6000, 8000) if orientamento == 1 else (8000, 6000)

    fette = fette_scontrino(_foto(*misure, orientamento))

    assert {f.larghezza for f in fette} == {LATO_MAX_PX}
