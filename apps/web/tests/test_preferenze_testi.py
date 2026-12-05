"""Pagina `/preferenze`, testi e validazione puri (ticket 07 di lista-ottimizzata), senza
database né NiceGUI."""

from decimal import Decimal
from typing import Any

from spesometro_core import Attributo, Catena, TipoEsclusione
from spesometro_core.lista import CatenaAbituale

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.preferenze import testi


def _campi(**altri: Any) -> dict[str, Any]:
    return {
        "catena_abituale": "",
        "carte_fedelta": [],
        "soglia": "5",
        "max_negozi": 2,
        "sconto_percento": "20",
        "budget": "15",
        **altri,
    }


def test_valori_validi_diventano_preferenze() -> None:
    preferenze, errori = testi.valida(
        **_campi(
            catena_abituale="lidl",
            carte_fedelta=["coop", "lidl", "coop"],
            soglia="6,50 €",
            max_negozi=3,
            sconto_percento="25",
            budget="0",
        )
    )

    assert errori == []
    assert preferenze is not None
    assert preferenze.catena_abituale is Catena.LIDL
    assert preferenze.carte_fedelta == (Catena.LIDL, Catena.COOP)  # senza doppioni, in ordine
    assert preferenze.risparmio_minimo_per_negozio == Decimal("6.50")
    assert preferenze.max_negozi == 3
    assert preferenze.scorta_sconto_minimo == Decimal("0.25")
    assert preferenze.scorta_budget == Decimal(0)
    assert preferenze.esclusioni == ()


def test_catena_vuota_o_assente_vuol_dire_dedotta() -> None:
    for vuota in ("", None):
        preferenze, _ = testi.valida(**_campi(catena_abituale=vuota, carte_fedelta=None))
        assert preferenze is not None
        assert preferenze.catena_abituale is None
        assert preferenze.carte_fedelta == ()


def test_max_negozi_dal_testo_o_dal_select() -> None:
    for valore in (1, "2", " 3 "):
        preferenze, errori = testi.valida(**_campi(max_negozi=valore))
        assert errori == [], valore
        assert preferenze is not None


def test_valori_fuori_dai_limiti_danno_un_errore_per_campo() -> None:
    preferenze, errori = testi.valida(
        **_campi(
            catena_abituale="esselunga",
            carte_fedelta=["conad"],
            soglia="-1",
            max_negozi=4,
            sconto_percento="100",
            budget="abc",
        )
    )

    assert preferenze is None
    assert len(errori) == 6
    assert any(e.startswith("Catena abituale") for e in errori)
    assert any(e.startswith("Carte fedeltà") for e in errori)
    assert any(e.startswith("Soglia di viaggio") for e in errori)
    assert any(e.startswith("Numero massimo di negozi") for e in errori)
    assert any(e.startswith("Sconto minimo") for e in errori)
    assert any(e.startswith("Budget") for e in errori)


def test_numeri_non_accettati() -> None:
    casi = [
        {"max_negozi": 0},
        {"max_negozi": True},
        {"max_negozi": None},
        {"max_negozi": ""},
        {"sconto_percento": "0"},
        {"sconto_percento": "12,5"},  # nel database solo due decimali della frazione
        {"sconto_percento": ""},
        {"soglia": "1,234"},
        {"soglia": "NaN"},
        {"soglia": "Infinity"},
        {"soglia": "1000000"},
        {"budget": ""},
    ]
    for caso in casi:
        preferenze, errori = testi.valida(**_campi(**caso))
        assert preferenze is None, caso
        assert len(errori) == 1, caso


def test_sconto_ai_limiti() -> None:
    for percento, frazione in (("1", "0.01"), ("99", "0.99"), ("20 %", "0.2")):
        preferenze, _ = testi.valida(**_campi(sconto_percento=percento))
        assert preferenze is not None
        assert preferenze.scorta_sconto_minimo == Decimal(frazione)


def test_numeri_per_i_campi() -> None:
    assert testi.numero_campo(Decimal("5.00")) == "5"
    assert testi.numero_campo(Decimal("2.50")) == "2,5"
    assert testi.numero_campo(Decimal("0")) == "0"
    assert testi.percentuale_campo(Decimal("0.20")) == "20"


def test_catena_dedotta_mostrata() -> None:
    dedotta = CatenaAbituale(Catena.COOP, dedotta=True)

    assert testi.opzioni_catena_abituale(dedotta)[""] == "Dedotta dagli scontrini (Coop)"
    assert testi.opzioni_catena_abituale(None)[""] == "Dedotta dagli scontrini"
    assert testi.opzioni_catena_abituale(None)["altra"] == "Altro negozio"
    assert "Coop" in testi.testo_dedotta(dedotta)
    assert "Nessuno scontrino" in testi.testo_dedotta(None)


def test_carte_senza_altro_negozio() -> None:
    assert testi.opzioni_carte() == {"lidl": "Lidl", "eurospin": "Eurospin", "coop": "Coop"}


def test_testo_esclusione() -> None:
    assert (
        testi.testo_esclusione(Attributo.FRUTTA_A_GUSCIO, TipoEsclusione.ALLERGIA)
        == "Frutta a guscio · allergia"
    )
    assert set(testi.NOMI_ATTRIBUTO) == set(Attributo)
    assert set(testi.NOMI_TIPO) == set(TipoEsclusione)
