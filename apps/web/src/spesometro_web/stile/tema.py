"""Tema globale «Scaffale»: font nel repo, CSS e colori di Quasar (DESIGN.md, ADR 0032).

I token stanno in tre posti che cambiano insieme: `DESIGN.md`, `static/scaffale.css` e qui.
`applica_tema` va chiamato una volta, al montaggio della UI: il CSS è condiviso da tutte le pagine
e i font sono serviti dall'app (mai da Google Fonts).
"""

import hashlib
from pathlib import Path

from nicegui import app, ui

CARTELLA_STATICA = Path(__file__).parent / "static"
PERCORSO_STATICO = "/stile"

BANCO = "#E4E5E2"
CARTA = "#FFFFFF"
INCHIOSTRO = "#16161A"
INCHIOSTRO_2 = "#56534C"
RIGA = "#CFCBC1"
GIALLO_OFFERTA = "#FFD60A"
ROSSO_PREZZO = "#A1260D"
GRIGIO_STIMA = "#66625A"
BLU_PENNA = "#1B3FA6"
DEMO_TESTO = "#7A5200"
DEMO_FONDO = "#FFF4C2"

# Così i componenti Quasar esistenti (bottoni, notify, dialog, input) prendono la palette.
COLORI_QUASAR = {
    "primary": INCHIOSTRO,
    "secondary": BLU_PENNA,
    "accent": INCHIOSTRO,  # il giallo resta solo al verdetto «conviene» (DESIGN.md)
    "dark": INCHIOSTRO,
    "positive": INCHIOSTRO,
    "negative": ROSSO_PREZZO,
    "info": BLU_PENNA,
    "warning": DEMO_TESTO,
}


def indirizzo(file: str) -> str:
    """L'indirizzo di un file di `static/` con la sua impronta in coda: a ogni deploy che lo
    cambia il browser lo riscarica invece di usare la copia in cache (visto l'8/12 col CSS sul
    login, dopo la PR 27)."""
    impronta = hashlib.sha256((CARTELLA_STATICA / file).read_bytes()).hexdigest()[:12]
    return f"{PERCORSO_STATICO}/{file}?v={impronta}"


def applica_tema() -> None:
    """Serve `static/` sotto `/stile` e aggiunge a ogni pagina il CSS, i colori del tema, il
    codice della foto (`foto.js`) e ciò che serve all'icona sulla schermata Home (`icona.py`)."""
    app.add_static_files(PERCORSO_STATICO, CARTELLA_STATICA)
    ui.add_head_html(
        f'<link rel="preload" href="{PERCORSO_STATICO}/fonts/archivo-latin.woff2" as="font" '
        'type="font/woff2" crossorigin>\n'
        f'<link rel="stylesheet" href="{indirizzo("scaffale.css")}">\n'
        f'<script src="{indirizzo("foto.js")}"></script>\n'
        f'<link rel="manifest" href="{PERCORSO_STATICO}/manifest.webmanifest">\n'
        f'<link rel="apple-touch-icon" href="{PERCORSO_STATICO}/icone/apple-touch-icon.png">\n'
        '<meta name="apple-mobile-web-app-title" content="Spesometro">\n'
        '<meta name="mobile-web-app-capable" content="yes">\n'
        f'<meta name="theme-color" content="{CARTA}">',
        shared=True,
    )
    app.colors(**COLORI_QUASAR)
