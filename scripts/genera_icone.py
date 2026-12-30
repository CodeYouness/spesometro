"""Le icone dell'app sulla schermata Home (S6-2): un cartellino bianco su fondo inchiostro.

Niente giallo (vale solo per «conviene», ADR 0032), niente lettere, niente trasparenze e angoli
vivi: li arrotonda il telefono. Si lancia a mano solo se il disegno cambia, e le PNG si salvano nel
repo: `uv run python scripts/genera_icone.py`.
"""

from pathlib import Path

from PIL import Image, ImageDraw
from spesometro_web.stile.tema import CARTA, CARTELLA_STATICA, INCHIOSTRO

CARTELLA = CARTELLA_STATICA / "icone"
ICONE = {"icona-192.png": 192, "icona-512.png": 512, "apple-touch-icon.png": 180}
LARGHEZZA = 0.56  # del lato
ALTEZZA = 0.44
TAGLIO = 0.15  # l'angolo in alto a destra, come il cartellino «conviene»
SOVRACAMPIONE = 8


def disegna(lato: int) -> Image.Image:
    grande = lato * SOVRACAMPIONE
    icona = Image.new("RGB", (grande, grande), INCHIOSTRO)
    sinistra, destra = grande * (1 - LARGHEZZA) / 2, grande * (1 + LARGHEZZA) / 2
    alto, basso = grande * (1 - ALTEZZA) / 2, grande * (1 + ALTEZZA) / 2
    taglio = grande * TAGLIO
    ImageDraw.Draw(icona).polygon(
        [
            (sinistra, alto),
            (destra - taglio, alto),
            (destra, alto + taglio),
            (destra, basso),
            (sinistra, basso),
        ],
        fill=CARTA,
    )
    return icona.resize((lato, lato), Image.Resampling.LANCZOS)


def genera(cartella: Path = CARTELLA) -> None:
    cartella.mkdir(parents=True, exist_ok=True)
    for nome, lato in ICONE.items():
        disegna(lato).save(cartella / nome, optimize=True)


if __name__ == "__main__":
    genera()
