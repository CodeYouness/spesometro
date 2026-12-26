"""Il prompt `volantino-v3` ha una frase per ogni regola delle pagine della guida."""

from pathlib import Path

import pytest
from spesometro_core.estrazione_pagina_volantino import PROMPT_PAGINA, VERSIONE_PROMPT_PAGINA

GUIDA = Path(__file__).parents[1] / "COME_ANNOTARE.md"
SEZIONE = "## Regole delle pagine di volantino"

# (frase nella guida, frase nel prompt): una coppia per regola, più le regole 1 e 2 della guida.
REGOLE = [
    ("La pagina si annota per intero", "Leggi la pagina per intero: un'offerta per ogni prodotto"),
    (
        "`testo_grezzo` è il nome del prodotto",
        "`testo_grezzo` è il nome del prodotto come stampato",
    ),
    ("senza la marca", "senza la marca"),
    ("senza peso, formato o numero di pezzi", "senza peso, formato o numero di pezzi"),
    ("senza prezzi", "senza prezzi"),
    ("senza diciture promozionali", "senza diciture promozionali"),
    ("Un campo non stampato resta vuoto", "I campi non stampati restano `null` e non si calcolano"),
    ("prezzo al kg ricavato", "prezzo al kg ricavato"),
    ("validità dedotta dalla copertina", "validità dedotta dalla copertina"),
    ("La confezione va nell'unità base", "La confezione va nell'unità base (kg, L o pezzo)"),
    ("nella confezione va quello a cui si riferisce", "nella confezione va quello a cui si"),
    ("di solito il peso sgocciolato (0,12 kg)", "di solito il peso sgocciolato (0,12 kg)"),
    (
        "`prezzo_unitario` è quello stampato",
        "`prezzo_unitario` è quello stampato, con la sua unità",
    ),
    ("solo il numero, con il punto decimale", "solo il numero, con il punto decimale"),
    ("Lidl Plus, Family di Eurospin, soci Coop", "(Lidl Plus, Family, soci Coop)"),
    ("3×2, «il secondo a metà prezzo»", "3×2, «il secondo a metà prezzo»"),
    (
        "`sconto_dichiarato` è la percentuale stampata",
        "`sconto_dichiarato` è la percentuale stampata",
    ),
]
FRASI_AGGIUNTIVE = [
    "Non inventare offerte e non correggere i prezzi",
    "`carta_fedelta`",
    "`multi_acquisto`",
]


def _guida() -> str:
    return " ".join(GUIDA.read_text().split())


def _sezione() -> str:
    return " ".join(GUIDA.read_text().split(SEZIONE)[1].split("\n## ")[0].split())


def test_la_guida_ha_la_sezione_delle_pagine_con_sette_regole() -> None:
    righe = [
        r
        for r in GUIDA.read_text().split(SEZIONE)[1].split("\n## ")[0].splitlines()
        if r.startswith("- ")
    ]

    assert len(righe) == 7


@pytest.mark.parametrize(("nella_guida", "nel_prompt"), REGOLE)
def test_ogni_regola_della_guida_ha_la_sua_frase_nel_prompt(
    nella_guida: str, nel_prompt: str
) -> None:
    assert nella_guida in _guida()
    assert nel_prompt in PROMPT_PAGINA


@pytest.mark.parametrize("frase", FRASI_AGGIUNTIVE)
def test_le_convenzioni_del_prompt(frase: str) -> None:
    assert frase in PROMPT_PAGINA


def test_le_regole_di_unita_carta_multiacquisto_e_sconto_sono_nella_sezione() -> None:
    sezione = _sezione()
    for frase in (
        "La confezione va nell'unità base",
        "`carta_fedelta`",
        "`multi_acquisto`",
        "`sconto_dichiarato` è la percentuale stampata",
    ):
        assert frase in sezione


def test_la_versione_del_prompt_e_v3() -> None:
    assert VERSIONE_PROMPT_PAGINA == "volantino-v3"
