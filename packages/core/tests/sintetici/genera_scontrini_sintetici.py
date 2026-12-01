"""Genera gli scontrini SINTETICI usati per registrare le cassette (ADR 0011).

Testo disegnato con Pillow su un'immagine bianca: nessuna foto reale, nessun dato reale. Le
immagini e i JSON con i valori attesi sono committati accanto alle cassette e i test NON li
rigenerano: lo script si rilancia solo per cambiarli (poi vanno ri-registrate le cassette).

    uv run python packages/core/tests/sintetici/genera_scontrini_sintetici.py

Scontrini: `semplice` (4 righe), `con_sconto` (sconto di riga, reso, buono), `lungo` (più alto di
1540 px: più fette). Riusabile dai ticket 06 e 07 aggiungendo uno scontrino in `SCONTRINI`.
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

CARTELLA = Path(__file__).parent
LARGHEZZA = 640
MARGINE = 24
CORPO = 24
INTERLINEA = 34
Riga = tuple[str, str, str]  # testo, quantità, prezzo di riga (prima dello sconto)


def _euro(importo: Decimal) -> str:
    return f"{importo:.2f}".replace(".", ",")


def _scontrino(
    righe: list[tuple[str, str, str, str | None]],
    buoni: list[tuple[str, str]],
    *,
    ora: str,
) -> dict[str, Any]:
    """Righe (testo, quantità, prezzo, sconto) e buoni (descrizione, importo) -> valori attesi."""
    totale = sum((Decimal(p) - Decimal(s or "0") for _, _, p, s in righe), Decimal(0))
    totale -= sum((Decimal(i) for _, i in buoni), Decimal(0))
    return {
        "catena": "lidl",
        "data": "2026-11-02",
        "ora": ora,
        "totale": f"{totale:.2f}",
        "righe": [
            {"testo_grezzo": t, "quantita": q, "prezzo": p, **({"sconto": s} if s else {})}
            for t, q, p, s in righe
        ],
        "sconti_scontrino": [{"descrizione": d, "importo": i} for d, i in buoni],
    }


def _righe_del_lungo() -> list[tuple[str, str, str, str | None]]:
    prodotti = [
        "PANE CASSETTA", "LATTE PS UHT 1L", "PASTA PENNE 500G", "RISO CARNAROLI 1KG",
        "PASSATA POMODORO", "OLIO EVO 1L", "BISCOTTI FROLLINI", "YOGURT BIANCO 2X125G",
        "MOZZARELLA 125G", "PETTO DI POLLO", "INSALATA MISTA", "ACQUA NAT 6X1.5L",
        "CAFFE MACINATO", "ZUCCHERO 1KG", "FARINA 00 1KG", "UOVA FRESCHE 6PZ",
    ]  # fmt: skip
    prezzi = ["1.19", "0.99", "1.49", "2.29", "0.85", "5.49", "1.79", "1.35"]
    return [
        (f"{prodotti[i % len(prodotti)]} #{i + 1:02d}", "1", prezzi[i % len(prezzi)], None)
        for i in range(56)
    ]


SCONTRINI: dict[str, dict[str, Any]] = {
    "semplice": _scontrino(
        [
            ("LATTE PS UHT 1L", "2", "2.58", None),
            ("PASTA SPAGHETTI 500G", "3", "2.97", None),
            ("YOGURT BIANCO 2X125G", "1", "3.54", None),
            ("MELE GOLDEN SFUSE", "1.250", "2.31", None),
        ],
        [],
        ora="18:45",
    ),
    "con_sconto": _scontrino(
        [
            ("LATTE PS UHT 1L", "2", "2.58", None),
            ("BANANE", "1.250", "2.31", "0.31"),
            ("PASTA SPAGHETTI 500G", "3", "2.97", None),
            ("VUOTO A RENDERE", "1", "-0.50", None),
            ("YOGURT BIANCO 2X125G", "1", "3.54", None),
        ],
        [("BUONO SCONTO ESEMPIO", "0.50")],
        ora="09:12",
    ),
    "lungo": _scontrino(_righe_del_lungo(), [], ora="17:30"),
}


def _disegna(valori: dict[str, Any]) -> Image.Image:
    """Righe di testo (sinistra, destra): la colonna di destra è allineata a destra."""
    testo: list[tuple[str, str]] = [
        ("LIDL ITALIA S.R.L.", ""),
        ("VIA DELL'ESEMPIO 1 - CITTA FINTA", ""),
        (f"{valori['data'][8:]}/{valori['data'][5:7]}/{valori['data'][:4]}  {valori['ora']}", ""),
        ("-" * 38, ""),
    ]
    for riga in valori["righe"]:
        prezzo = Decimal(riga["prezzo"])
        quantita = riga["quantita"]
        testo.append((riga["testo_grezzo"], _euro(prezzo)))
        if quantita != "1":
            testo.append((f"   {quantita} x {_euro(prezzo / Decimal(quantita))}", ""))
        if "sconto" in riga:
            sconto = "-" + _euro(Decimal(riga["sconto"]))
            testo.append((f"   SCONTO {riga['testo_grezzo']}", sconto))
    for buono in valori["sconti_scontrino"]:
        testo.append((buono["descrizione"], "-" + _euro(Decimal(buono["importo"]))))
    testo += [
        ("-" * 38, ""),
        ("TOTALE EUR", _euro(Decimal(valori["totale"]))),
        ("", ""),
        ("GRAZIE E ARRIVEDERCI", ""),
    ]

    altezza = 2 * MARGINE + INTERLINEA * len(testo)
    immagine = Image.new("RGB", (LARGHEZZA, altezza), "white")
    disegno = ImageDraw.Draw(immagine)
    carattere = ImageFont.load_default(size=CORPO)
    for numero, (sinistra, destra) in enumerate(testo):
        y = MARGINE + numero * INTERLINEA
        disegno.text((MARGINE, y), sinistra, fill="black", font=carattere)
        disegno.text((LARGHEZZA - MARGINE, y), destra, fill="black", font=carattere, anchor="ra")
    return immagine


def main() -> None:
    for nome, valori in SCONTRINI.items():
        immagine = _disegna(valori)
        immagine.save(CARTELLA / f"{nome}.png", optimize=True)
        (CARTELLA / f"{nome}.json").write_text(
            json.dumps(valori, indent=2, ensure_ascii=False) + "\n"
        )
        print(f"{nome}: {immagine.width}x{immagine.height}, totale {valori['totale']}")


if __name__ == "__main__":
    main()
