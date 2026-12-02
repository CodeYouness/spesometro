"""Normalizzazione della riga di scontrino (SPEC §3.3 punto 1, ADR 0021).

Gli esempi vengono dalle righe annotate in `eval/golden/scontrini/`.
"""

import ast
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_core import normalizzazione
from spesometro_core.enumerazioni import Catena, UnitaBase, UnitaDiVendita
from spesometro_core.normalizzazione import Dimensione, normalizza_riga

UNO = Decimal(1)


@pytest.mark.parametrize(
    ("grezzo", "atteso"),
    [
        ("FAGIOLI BORLOTTI", "fagioli borlotti"),
        ("PATE DI OLIVE NERE", "pate di olive nere"),
        ("SANT'ANNA  ACQUA", "sant anna acqua"),
        ("POLLO ARROSTO S & I", "pollo arrosto s i"),
        ("  PISELLI   FINI ", "piselli fini"),
    ],
)
def test_testo_in_minuscolo_senza_punteggiatura_e_spazi_doppi(grezzo: str, atteso: str) -> None:
    assert normalizza_riga(grezzo, Catena.LIDL, UNO).testo == atteso


@pytest.mark.parametrize(
    ("grezzo", "catena", "atteso"),
    [
        ("BOCC.GATTO IN GEL", Catena.LIDL, "bocconcini gatto in gel"),
        ("BOCCONCI.GATTO MANZO", Catena.LIDL, "bocconcini gatto manzo"),
        ("BAST.GAT.POLL.FEGATO", Catena.LIDL, "bastoncini gatto pollo fegato"),
        ("PATE' GA.MANZO VERD.", Catena.LIDL, "pate gatto manzo verdure"),
        ("PATE' GA.POLLO TACCH", Catena.LIDL, "pate gatto pollo tacchino"),
        ("CONTROFIL. DI POLLO", Catena.LIDL, "controfiletto di pollo"),
        ("PINSA ALLA ROMAN.XXL", Catena.LIDL, "pinsa alla romana xxl"),
        ("LATTE IT PS NO OGM", Catena.LIDL, "latte italiano parzialmente scremato no ogm"),
        ("RISOTTO ZAFFER.PORC.", Catena.LIDL, "risotto zafferano porcini"),
        ("KNORR RISOTTO MILAN.", Catena.LIDL, "knorr risotto milanese"),
        ("SANT'ANNA ACQUA MIN.", Catena.LIDL, "sant anna acqua minerale"),
        ("YOMO DELTA YOG.GREC.", Catena.LIDL, "yomo delta yogurt greco"),
        ("MIELE MILLEF.SQUEEZE", Catena.LIDL, "miele millefiori squeeze"),
        ("FETTI.SCELT.SCOTTONA", Catena.LIDL, "fettine scelte scottona"),
        ("BARR. GELATO CARAMEL", Catena.LIDL, "barrette gelato caramello"),
        ("SACCH.ORTOFR.BIOGRAD", Catena.LIDL, "sacchetto ortofrutta biodegradabile"),
        ("SHOPPER BIODEGRAD.", Catena.LIDL, "shopper biodegradabile"),
        ("BARILLA PESTO BASILI", Catena.LIDL, "barilla pesto basilico"),
        ("FETT BIO FRUMEN FORM", Catena.LIDL, "fett bio frumento form"),
        ("FOCAC.SCA.UV.PIN", Catena.LIDL, "focaccia sca uv pin"),
        ("PIZZA ALLA PALA BIAN", Catena.ALTRA, "pizza alla pala bianca"),
        ("MOZZ.VALLELATA 880GR", Catena.ALTRA, "mozzarella vallelata 880g"),
        ("MOZ.VALLELATA 720 GR", Catena.ALTRA, "mozzarella vallelata 720g"),
        ("EX.OLIVA CORICELLI 1", Catena.ALTRA, "extravergine oliva coricelli 1"),
        ("TON. 1884 O.O.", Catena.ALTRA, "tonno 1884 olio oliva"),
    ],
)
def test_abbreviazioni_note_della_catena_sciolte(grezzo: str, catena: Catena, atteso: str) -> None:
    assert normalizza_riga(grezzo, catena, UNO).testo == atteso


def test_abbreviazioni_di_una_catena_non_valgono_per_le_altre() -> None:
    assert normalizza_riga("LATTE IT PS", Catena.ALTRA, UNO).testo == "latte it ps"


@pytest.mark.parametrize(
    ("una", "altra"),
    [
        ("PATE' GA.POLLO TACCH", "pate ga pollo tacch"),
        ("PATÈ GA. POLLO  TACCH.", "Pate' Ga.Pollo Tacch"),
        ("BOCC.GATTO IN GEL", "bocc gatto in gel"),
        ("MOZ.VALLELATA 720 GR", "moz vallelata 720gr"),
        ("YOG.MULLER 2X125GR", "Yog. Muller 2 x 125 gr"),
    ],
)
def test_righe_diverse_solo_per_maiuscole_spazi_o_punteggiatura_danno_lo_stesso_testo(
    una: str, altra: str
) -> None:
    assert (
        normalizza_riga(una, Catena.LIDL, UNO).testo
        == normalizza_riga(altra, Catena.LIDL, UNO).testo
    )


# Il golden set stampa solo grammi: le righe con kg, ml, cl e L sono costruite sullo stesso stile
# («LATTE PS UHT 1L» è l'esempio della SPEC §3.3).
@pytest.mark.parametrize(
    ("grezzo", "catena", "quantita", "unita", "base", "unita_base"),
    [
        ("BRIE PRESIDENT 200GR", Catena.ALTRA, "200", "g", "0.2", UnitaBase.KG),
        ("MOZ.VALLELATA 720 GR", Catena.ALTRA, "720", "g", "0.72", UnitaBase.KG),
        ("MOZZ.VALLELATA 880GR", Catena.ALTRA, "880", "g", "0.88", UnitaBase.KG),
        ("ZUCCHERO SEMOLATO 1KG", Catena.LIDL, "1", "kg", "1", UnitaBase.KG),
        ("PANNA CUCINA 200ML", Catena.LIDL, "200", "ml", "0.2", UnitaBase.L),
        ("BIRRA LAGER 33CL", Catena.LIDL, "33", "cl", "0.33", UnitaBase.L),
        ("LATTE PS UHT 1L", Catena.LIDL, "1", "l", "1", UnitaBase.L),
        ("OLIO SEMI 1,5 LT", Catena.LIDL, "1.5", "l", "1.5", UnitaBase.L),
    ],
)
def test_dimensione_stampata_letta_e_convertita_in_unita_base(
    grezzo: str, catena: Catena, quantita: str, unita: str, base: str, unita_base: UnitaBase
) -> None:
    dimensione = normalizza_riga(grezzo, catena, UNO).dimensione

    assert dimensione == Dimensione(
        pezzi=1,
        quantita=Decimal(quantita),
        unita=unita,
        quantita_base=Decimal(base),
        unita_base=unita_base,
    )


@pytest.mark.parametrize(
    ("grezzo", "catena", "pezzi", "quantita", "unita", "base", "unita_base", "testo"),
    [
        (
            "YOG.MULLER 2X125GR",
            Catena.ALTRA,
            2,
            "125",
            "g",
            "0.25",
            UnitaBase.KG,
            "yogurt muller 2x125g",
        ),
        (
            "TON. 1884 O.O.G70X6",
            Catena.ALTRA,
            6,
            "70",
            "g",
            "0.42",
            UnitaBase.KG,
            "tonno 1884 olio oliva 6x70g",
        ),
        (
            "ACQUA NATURALE 6X1,5L",
            Catena.LIDL,
            6,
            "1.5",
            "l",
            "9",
            UnitaBase.L,
            "acqua naturale 6x1,5l",
        ),
    ],
)
def test_multipack_portato_al_totale_in_unita_base(
    grezzo: str,
    catena: Catena,
    pezzi: int,
    quantita: str,
    unita: str,
    base: str,
    unita_base: UnitaBase,
    testo: str,
) -> None:
    riga = normalizza_riga(grezzo, catena, UNO)

    assert riga.dimensione == Dimensione(
        pezzi=pezzi,
        quantita=Decimal(quantita),
        unita=unita,
        quantita_base=Decimal(base),
        unita_base=unita_base,
    )
    assert riga.testo == testo


@pytest.mark.parametrize(
    ("grezzo", "quantita"),
    [
        ("BANANE", "0.786"),
        ("POMODORI GRAPPOLO", "0.790"),
        ("FETTI.SCELT.SCOTTONA", "0.356"),
    ],
)
def test_quantita_con_decimali_e_riga_a_peso_al_kg_senza_dimensione(
    grezzo: str, quantita: str
) -> None:
    riga = normalizza_riga(grezzo, Catena.LIDL, Decimal(quantita))

    assert riga.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
    assert riga.unita_base is UnitaBase.KG
    assert riga.dimensione is None


@pytest.mark.parametrize(
    ("grezzo", "quantita"),
    [
        ("BAGUETTE", "7"),
        ("LATTUGHINO BIO", "1"),
        # `receipt_line.quantita` è NUMERIC(10,3): dal database torna «1.000», che è intera.
        ("CETRIOLI LUGHI PZ", "1.000"),
        ("SANT'ANNA ACQUA MIN.", "12"),
    ],
)
def test_quantita_intera_non_decide_il_peso(grezzo: str, quantita: str) -> None:
    riga = normalizza_riga(grezzo, Catena.LIDL, Decimal(quantita))

    assert riga.unita_di_vendita is None
    assert riga.unita_base is None


def test_il_testo_normalizzato_non_dipende_dalla_quantita() -> None:
    a_pezzo = normalizza_riga("MOZ.VALLELATA 720 GR", Catena.ALTRA, UNO)
    a_peso = normalizza_riga("MOZ.VALLELATA 720 GR", Catena.ALTRA, Decimal("0.734"))

    assert a_peso.testo == a_pezzo.testo == "mozzarella vallelata 720g"
    assert a_peso.dimensione is None


def test_quantita_intera_con_formato_stampato_prende_l_unita_base_dal_formato() -> None:
    riga = normalizza_riga("BRIE PRESIDENT 200GR", Catena.ALTRA, UNO)

    assert riga.unita_di_vendita is None
    assert riga.unita_base is UnitaBase.KG


# Sacchetti, shopper e borse vengono dal golden set; cauzione e vuoto a rendere no (nessuno dei
# 10 scontrini ne ha): le righe sono costruite sullo stesso stile.
@pytest.mark.parametrize(
    ("grezzo", "catena"),
    [
        ("SHOPPER BIODEGRAD.", Catena.LIDL),
        ("SACCH.ORTOFR.BIOGRAD", Catena.LIDL),
        ("CONAD SPORTINE MEDIE", Catena.ALTRA),
        ("BORSA SPESA 52X65", Catena.ALTRA),
        ("BORSA BIO 30X10X59", Catena.ALTRA),
        ("CAUZIONE BOTTIGLIA", Catena.ALTRA),
        ("VUOTO A RENDERE", Catena.ALTRA),
        ("VUOTI A RENDERE", Catena.COOP),
    ],
)
def test_sacchetti_borse_shopper_cauzioni_e_vuoti_sono_non_prodotto(
    grezzo: str, catena: Catena
) -> None:
    assert normalizza_riga(grezzo, catena, UNO).non_prodotto


@pytest.mark.parametrize(
    ("grezzo", "catena"),
    [
        ("LATTE IT PS NO OGM", Catena.LIDL),
        ("PATATE PREF.FORNO", Catena.ALTRA),
        ("CONTENIT SALVAFRESC-0496690", Catena.LIDL),
        ("MULLERMILK GEOLIER", Catena.ALTRA),
        # Prodotti veri con parole vicine a quelle dei «non prodotto».
        ("PIATTI BIODEGRAD.", Catena.LIDL),
        ("BORSA FRIGO", Catena.ALTRA),
    ],
)
def test_le_righe_di_prodotto_non_sono_non_prodotto(grezzo: str, catena: Catena) -> None:
    assert not normalizza_riga(grezzo, catena, UNO).non_prodotto


def test_il_reso_di_un_prodotto_resta_un_prodotto() -> None:
    """Un reso stampa il testo del prodotto con prezzo negativo: si abbina come le altre righe.

    La normalizzazione non riceve il prezzo: decide solo il testo, e il testo è di un prodotto.
    """
    reso = normalizza_riga("YOGURT GRECO COLATO", Catena.LIDL, UNO)

    assert not reso.non_prodotto
    assert reso.testo == "yogurt greco colato"


@pytest.mark.parametrize(
    ("grezzo", "catena"),
    [
        ("FETA XXL", Catena.LIDL),
        ("SANT'ANNA ACQUA MIN.", Catena.LIDL),
        ("CIPOLLOTTI PZ", Catena.LIDL),
        ("EX.OLIVA CORICELLI 1", Catena.ALTRA),
        ("BORSA SPESA 52X65", Catena.ALTRA),
        ("BORSA BIO 30X10X59", Catena.ALTRA),
        ("CONTENIT SALVAFRESC-0496690", Catena.LIDL),
        ("TON. 1884 O.O.", Catena.ALTRA),
    ],
)
def test_riga_senza_formato_stampato_resta_senza_dimensione(grezzo: str, catena: Catena) -> None:
    assert normalizza_riga(grezzo, catena, UNO).dimensione is None


def test_il_modulo_non_legge_file_ne_rete_e_importa_solo_libreria_standard_e_core() -> None:
    sorgente = Path(normalizzazione.__file__).read_text()
    albero = ast.parse(sorgente)
    importati = {
        nome
        for nodo in ast.walk(albero)
        for nome in (
            [alias.name for alias in nodo.names]
            if isinstance(nodo, ast.Import)
            else [nodo.module or ""]
            if isinstance(nodo, ast.ImportFrom)
            else []
        )
    }
    chiamate = {
        nodo.func.id
        for nodo in ast.walk(albero)
        if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Name)
    }

    puri = {"re", "unicodedata", "dataclasses", "decimal", "collections.abc"}
    assert {m for m in importati if not m.startswith("spesometro_core.")} <= puri
    assert not chiamate & {"open", "__import__", "exec", "eval"}


def test_importare_la_normalizzazione_non_carica_moduli_web_o_db() -> None:
    vietati = ("nicegui", "fastapi", "starlette", "sqlalchemy", "asyncpg", "psycopg", "httpx2")
    codice = (
        "import sys; import spesometro_core.normalizzazione; "
        f"print([m for m in {vietati!r} if m in sys.modules])"
    )
    risultato = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True)

    assert risultato.returncode == 0, risultato.stderr
    assert risultato.stdout.strip() == "[]"
