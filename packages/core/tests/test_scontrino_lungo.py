"""Lo scontrino sintetico lungo: due fette che condividono almeno una riga di testo."""

import io
from pathlib import Path

from PIL import Image, ImageChops
from spesometro_core.riduzione_immagine import SOVRAPPOSIZIONE_PX, fette_scontrino

SINTETICI = Path(__file__).parent / "sintetici"


def _pixel_scuri(immagine: Image.Image) -> int:
    return sum(immagine.convert("L").histogram()[:128])


def test_lo_scontrino_lungo_da_due_fette_con_una_riga_visibile_in_entrambe() -> None:
    fette = fette_scontrino((SINTETICI / "lungo.png").read_bytes())

    assert len(fette) == 2
    prima = Image.open(io.BytesIO(fette[0].jpeg)).convert("L")
    seconda = Image.open(io.BytesIO(fette[1].jpeg)).convert("L")
    fondo_prima = prima.crop((0, prima.height - SOVRAPPOSIZIONE_PX, prima.width, prima.height))
    cima_seconda = seconda.crop((0, 0, seconda.width, SOVRAPPOSIZIONE_PX))
    # La fascia comune ha testo (non è bianca) ed è la stessa nelle due fette (salvo JPEG).
    assert _pixel_scuri(fondo_prima) > 200
    scarto = ImageChops.difference(fondo_prima, cima_seconda)
    assert scarto.getextrema()[1] < 80
