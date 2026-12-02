"""Golden set del matching: `valida` lo controlla e ogni errore nomina file e campo."""

import itertools
import json
from pathlib import Path
from typing import Any

import pytest
from spesometro_eval.cli import main

# Uno scontrino di 12 righe: 11 prodotti in 6 gruppi e un sacchetto.
TESTI = [f"ARTICOLO {n}" for n in range(1, 12)] + ["SHOPPER"]


def scrivi(percorso: Path, dati: Any) -> Path:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(json.dumps(dati))
    return percorso


def etichetta(riga: int) -> dict[str, Any]:
    testo = TESTI[riga - 1]
    if testo == "SHOPPER":
        return {"riga": riga, "testo_grezzo": testo, "non_prodotto": True}
    return {
        "riga": riga,
        "testo_grezzo": testo,
        "prodotto": f"prodotto-{riga}",
        "gruppo": f"gruppo-{(riga + 1) // 2}",
    }


def rif(riga: int, scontrino: str = "s1") -> dict[str, Any]:
    return {"scontrino": scontrino, "riga": riga, "testo_grezzo": TESTI[riga - 1]}


def coppie_valide(quante: int = 50) -> list[dict[str, Any]]:
    """Le prime `quante` coppie tra gli 11 prodotti, coerenti con i gruppi di `etichetta`."""
    combinazioni = itertools.combinations(range(1, 12), 2)
    return [
        {"a": rif(a), "b": rif(b), "stesso_gruppo": (a + 1) // 2 == (b + 1) // 2}
        for a, b in itertools.islice(combinazioni, quante)
    ]


class Golden:
    def __init__(self, base: Path) -> None:
        self.cartella = base / "golden"
        self.data = base / "data"
        self.matching = self.cartella / "matching"
        scrivi(self.cartella / "testata.json", {"versione": "1", "data": "2026-11-25"})
        righe = [{"testo_grezzo": t, "quantita": "1", "prezzo": "1.00"} for t in TESTI]
        self.scontrino("s1", righe)
        self.testata()
        self.annotazione("s1", [etichetta(n) for n in range(1, 13)])
        self.coppie(coppie_valide())

    def scontrino(self, nome: str, righe: list[dict[str, Any]]) -> Path:
        contenuto = {"catena": "lidl", "data": "2026-11-02", "totale": "12.00", "righe": righe}
        dati = {"immagine": f"scontrini/{nome}.jpg", "contenuto": contenuto}
        return scrivi(self.cartella / "scontrini" / f"{nome}.json", dati)

    def testata(self, **override: Any) -> Path:
        dati = {"versione": "1", "data": "2026-12-02", "precompilato": True} | override
        return scrivi(self.matching / "testata.json", dati)

    def annotazione(self, nome: str, righe: list[dict[str, Any]]) -> Path:
        return scrivi(self.matching / "scontrini" / f"{nome}.json", {"righe": righe})

    def coppie(self, coppie: list[dict[str, Any]]) -> Path:
        return scrivi(self.matching / "coppie.json", {"coppie": coppie})

    def valida(self) -> int:
        return main(["valida", "--golden", str(self.cartella), "--data", str(self.data)])


@pytest.fixture
def golden(tmp_path: Path) -> Golden:
    return Golden(tmp_path)


def test_golden_set_valido_passa(golden: Golden, capsys: pytest.CaptureFixture[str]) -> None:
    assert golden.valida() == 0

    out = capsys.readouterr().out
    assert "matching versione 1" in out
    assert "12 righe" in out
    assert "50 coppie" in out


def test_il_golden_set_del_repo_ha_78_righe_e_50_coppie(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["valida", "--data", str(tmp_path)]) == 0

    assert "matching versione 1, precompilato: 78 righe, 50 coppie" in capsys.readouterr().out


def test_senza_cartella_del_matching_valida_solo_l_estrazione(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    for f in sorted(golden.matching.rglob("*.json")):
        f.unlink()
    (golden.matching / "scontrini").rmdir()
    golden.matching.rmdir()

    assert golden.valida() == 0
    assert "matching" not in capsys.readouterr().out


def errore_di_valida(golden: Golden, capsys: pytest.CaptureFixture[str]) -> str:
    assert golden.valida() == 1
    return capsys.readouterr().err


def test_riga_mancante_nomina_file_e_riga(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    golden.annotazione("s1", [etichetta(n) for n in range(1, 13) if n != 4])

    err = errore_di_valida(golden, capsys)

    assert "matching/scontrini/s1.json" in err
    assert "righe" in err
    assert "riga 4" in err


def test_testo_grezzo_diverso_dallo_scontrino_nomina_file_riga_e_campo(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    righe = [etichetta(n) for n in range(1, 13)]
    righe[2]["testo_grezzo"] = "ARTICOLO TRE"
    golden.annotazione("s1", righe)

    err = errore_di_valida(golden, capsys)

    assert "matching/scontrini/s1.json: riga 3, campo 'testo_grezzo'" in err
    assert "ARTICOLO 3" in err


def test_riga_oltre_la_fine_dello_scontrino(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = {"riga": 13, "testo_grezzo": "ARTICOLO 13", "prodotto": "p", "gruppo": "g"}
    golden.annotazione("s1", [etichetta(n) for n in range(1, 13)] + [extra])

    assert "riga 13 inesistente" in errore_di_valida(golden, capsys)


def test_riga_annotata_due_volte(golden: Golden, capsys: pytest.CaptureFixture[str]) -> None:
    golden.annotazione("s1", [etichetta(n) for n in range(1, 13)] + [etichetta(2)])

    assert "riga 2 annotata più volte" in errore_di_valida(golden, capsys)


def test_annotazione_di_uno_scontrino_che_non_esiste(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    golden.annotazione("fantasma", [etichetta(1)])

    err = errore_di_valida(golden, capsys)

    assert "matching/scontrini/fantasma.json" in err
    assert "nessuno scontrino" in err


def test_scontrino_senza_annotazione_del_matching(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    golden.scontrino("s2", [{"testo_grezzo": "LATTE", "quantita": "1", "prezzo": "1.00"}])

    err = errore_di_valida(golden, capsys)

    assert "scontrini/s2.json" in err
    assert "annotazione del matching" in err


@pytest.mark.parametrize(
    ("riga", "messaggio"),
    [
        ({"prodotto": "p"}, "servono prodotto e gruppo"),
        ({"non_prodotto": True, "prodotto": "p"}, "non ha prodotto né gruppo"),
        ({"prodotto": "Latte UHT", "gruppo": "g"}, "prodotto"),
    ],
)
def test_etichetta_non_valida_nomina_file_e_campo(
    golden: Golden, capsys: pytest.CaptureFixture[str], riga: dict[str, Any], messaggio: str
) -> None:
    righe = [etichetta(n) for n in range(1, 13)]
    righe[0] = {"riga": 1, "testo_grezzo": "ARTICOLO 1"} | riga
    golden.annotazione("s1", righe)

    err = errore_di_valida(golden, capsys)

    assert "matching/scontrini/s1.json" in err
    assert "righe.0" in err
    assert messaggio in err


def test_un_prodotto_con_due_gruppi_nomina_file_e_righe(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    golden.scontrino("s2", [{"testo_grezzo": "ART. 1", "quantita": "1", "prezzo": "1.00"}])
    stesso_prodotto = {"prodotto": "prodotto-1", "gruppo": "gruppo-altro"}
    golden.annotazione("s2", [{"riga": 1, "testo_grezzo": "ART. 1"} | stesso_prodotto])

    err = errore_di_valida(golden, capsys)

    assert "matching/scontrini/s2.json: riga 1, campo 'gruppo'" in err
    assert "prodotto-1" in err
    assert "matching/scontrini/s1.json riga 1" in err


def test_lo_stesso_prodotto_in_due_scontrini_con_lo_stesso_gruppo_va_bene(
    golden: Golden,
) -> None:
    golden.scontrino("s2", [{"testo_grezzo": "ART. 1", "quantita": "1", "prezzo": "1.00"}])
    stesso_prodotto = {"prodotto": "prodotto-1", "gruppo": "gruppo-1"}
    golden.annotazione("s2", [{"riga": 1, "testo_grezzo": "ART. 1"} | stesso_prodotto])

    assert golden.valida() == 0


@pytest.mark.parametrize("quante", [49, 51])
def test_le_coppie_devono_essere_50(
    golden: Golden, capsys: pytest.CaptureFixture[str], quante: int
) -> None:
    golden.coppie(coppie_valide(quante))

    err = errore_di_valida(golden, capsys)

    assert "matching/coppie.json: campo 'coppie'" in err
    assert f"{quante} coppie, ne servono 50" in err


@pytest.mark.parametrize(
    "riferimento",
    [
        {"scontrino": "s1", "riga": 40, "testo_grezzo": "ARTICOLO 40"},
        {"scontrino": "fantasma", "riga": 1, "testo_grezzo": "ARTICOLO 1"},
    ],
)
def test_coppia_che_punta_a_una_riga_inesistente(
    golden: Golden, capsys: pytest.CaptureFixture[str], riferimento: dict[str, Any]
) -> None:
    coppie = coppie_valide()
    coppie[6]["b"] = riferimento
    golden.coppie(coppie)

    err = errore_di_valida(golden, capsys)

    assert "matching/coppie.json: coppia 7, campo 'b'" in err
    assert "inesistente" in err


def con_coppia_7(golden: Golden, **coppia: Any) -> None:
    coppie = coppie_valide()
    coppie[6] |= coppia
    golden.coppie(coppie)


def test_coppia_con_testo_grezzo_diverso_dalla_riga(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    con_coppia_7(golden, a=rif(2) | {"testo_grezzo": "ARTICOLO DUE"})

    err = errore_di_valida(golden, capsys)

    assert "matching/coppie.json: coppia 7, campo 'a.testo_grezzo'" in err
    assert "ARTICOLO 2" in err


def test_coppia_con_una_riga_non_prodotto(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    con_coppia_7(golden, b=rif(12), stesso_gruppo=False)

    err = errore_di_valida(golden, capsys)

    assert "coppia 7, campo 'b'" in err
    assert "non prodotto" in err


def test_coppia_di_una_riga_con_se_stessa(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    con_coppia_7(golden, a=rif(5), b=rif(5), stesso_gruppo=True)

    assert "coppia 7: a e b sono la stessa riga" in errore_di_valida(golden, capsys)


def test_coppia_ripetuta_anche_a_parti_invertite(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    prima = coppie_valide()[0]
    con_coppia_7(golden, a=prima["b"], b=prima["a"], stesso_gruppo=prima["stesso_gruppo"])

    assert "coppia 7 ripete la coppia 1" in errore_di_valida(golden, capsys)


def test_coppia_in_contraddizione_con_le_etichette_di_gruppo(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    con_coppia_7(golden, a=rif(9), b=rif(10), stesso_gruppo=False)  # entrambe in gruppo-5

    err = errore_di_valida(golden, capsys)

    assert "coppia 7, campo 'stesso_gruppo'" in err
    assert "gruppo-5" in err


def test_testata_del_matching_mancante(golden: Golden, capsys: pytest.CaptureFixture[str]) -> None:
    (golden.matching / "testata.json").unlink()

    assert "matching/testata.json: file mancante" in errore_di_valida(golden, capsys)


def test_testata_del_matching_senza_precompilato(
    golden: Golden, capsys: pytest.CaptureFixture[str]
) -> None:
    scrivi(golden.matching / "testata.json", {"versione": "1", "data": "2026-12-02"})

    err = errore_di_valida(golden, capsys)

    assert "matching/testata.json" in err
    assert "precompilato" in err
