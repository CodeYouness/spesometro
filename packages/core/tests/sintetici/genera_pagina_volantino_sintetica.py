"""Genera la pagina di volantino SINTETICA usata per registrare la cassetta Haiku (ADR 0011).

Quattro riquadri disegnati con Pillow su un'immagine bianca: nessuna pagina reale, nessuna marca
reale. Il prezzo al kg dei biscotti è volutamente incoerente (750 g a 1,49 € non fanno 4,90 €/kg):
il validatore (ADR 0018) deve scartarli. Confezione e prezzo unitario sono nella stessa unità, ed è
questo che attiva il controllo. Immagine e JSON dei valori attesi sono committati accanto alle
cassette e i test NON li rigenerano: lo script si rilancia solo per cambiarli (poi va ri-registrata
la cassetta).

    uv run python packages/core/tests/sintetici/genera_pagina_volantino_sintetica.py
"""

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

CARTELLA = Path(__file__).parent
LARGHEZZA = 900
MARGINE = 30
ALTEZZA_RIQUADRO = 210
INTESTAZIONE = 110

OFFERTE: list[dict[str, Any]] = [
    {
        "nome": "PASTA PENNE RIGATE",
        "confezione": "500 g",
        "per": "al kg",
        "prezzo": "0,89",
        "unitario": "1,78",
        "coerente": True,
    },
    {
        "nome": "LATTE UHT INTERO",
        "confezione": "1 L",
        "per": "al litro",
        "prezzo": "1,15",
        "unitario": "1,15",
        "coerente": True,
    },
    {
        "nome": "PASSATA DI POMODORO",
        "confezione": "700 g",
        "per": "al kg",
        "prezzo": "1,05",
        "unitario": "1,50",
        "coerente": True,
    },
    {
        "nome": "BISCOTTI FROLLINI",
        "confezione": "750 g",
        "per": "al kg",
        "prezzo": "1,49",
        "unitario": "4,90",  # incoerente: 0,75 kg x 4,90 = 3,68 contro 1,49
        "coerente": False,
    },
]


def _disegna() -> Image.Image:
    altezza = INTESTAZIONE + ALTEZZA_RIQUADRO * len(OFFERTE) + MARGINE
    immagine = Image.new("RGB", (LARGHEZZA, altezza), "white")
    d = ImageDraw.Draw(immagine)
    titolo = ImageFont.load_default(size=44)
    nome = ImageFont.load_default(size=34)
    piccolo = ImageFont.load_default(size=28)
    prezzo = ImageFont.load_default(size=72)

    d.text((MARGINE, 30), "SUPERMERCATO ESEMPIO - OFFERTE", fill="black", font=titolo)
    for i, o in enumerate(OFFERTE):
        y = INTESTAZIONE + i * ALTEZZA_RIQUADRO
        d.rectangle(
            (MARGINE, y, LARGHEZZA - MARGINE, y + ALTEZZA_RIQUADRO - 20), outline="black", width=3
        )
        d.text((MARGINE + 25, y + 25), o["nome"], fill="black", font=nome)
        d.text((MARGINE + 25, y + 80), f"confezione {o['confezione']}", fill="black", font=piccolo)
        d.text(
            (MARGINE + 25, y + 125),
            f"prezzo {o['per']}: {o['unitario']}",
            fill="black",
            font=piccolo,
        )
        d.text(
            (LARGHEZZA - MARGINE - 25, y + 60),
            f"EUR {o['prezzo']}",
            fill="black",
            font=prezzo,
            anchor="ra",
        )
    return immagine


def main() -> None:
    immagine = _disegna()
    immagine.save(CARTELLA / "pagina_volantino.png", optimize=True)
    (CARTELLA / "pagina_volantino.json").write_text(
        json.dumps({"offerte": OFFERTE}, indent=2, ensure_ascii=False) + "\n"
    )
    print(f"pagina_volantino: {immagine.width}x{immagine.height}, {len(OFFERTE)} offerte")


if __name__ == "__main__":
    main()
