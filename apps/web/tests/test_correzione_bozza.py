"""Correzione della bozza: logica pura, senza database (ticket 12).

La bozza in modifica è lo stato della pagina: testi come li scrive l'utente. Da lì lo
`Scontrino` del dominio (campi vuoti come mancanti), le violazioni con il campo nominato, la
discrepanza e lo stato `auto`/`rivisto` di ogni riga. Scontrino sintetico.
"""

import json
import uuid
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from spesometro_core import Scontrino, StatoProvenienza
from spesometro_web.salvataggio.conferma import ScontrinoDaSalvare, da_salvare
from spesometro_web.salvataggio.vista_bozza import (
    BozzaInModifica,
    BozzaNonValida,
    BozzaValida,
    RigaInModifica,
    ScontoInModifica,
    bozza_in_modifica,
    discrepanza_della_bozza,
    leggi_bozza,
)

SINTETICI = Path(__file__).parents[3] / "packages" / "core" / "tests" / "sintetici"
UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
RECEIPT_ID = uuid.UUID("99999999-8888-7777-6666-555555555555")
AUTO = StatoProvenienza.AUTO
RIVISTO = StatoProvenienza.RIVISTO


def _json(nome: str = "con_sconto.json") -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


def _estratto(**campi: Any) -> Scontrino:
    return Scontrino.model_validate({**_json(), **campi})


def _valida(bozza: Any) -> BozzaValida:
    letta = leggi_bozza(bozza)
    assert isinstance(letta, BozzaValida), letta
    return letta


def test_la_bozza_non_modificata_torna_lo_scontrino_estratto_con_righe_auto() -> None:
    estratto = _estratto()

    letta = _valida(bozza_in_modifica(estratto))

    assert letta.scontrino == estratto
    assert letta.stati == [AUTO] * 5


def test_una_riga_dal_prezzo_corretto_e_rivisto_le_altre_auto() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[1].prezzo = "2,41"

    letta = _valida(bozza)

    assert letta.scontrino.righe[1].prezzo == Decimal("2.41")
    assert letta.stati == [AUTO, RIVISTO, AUTO, AUTO, AUTO]


def test_una_riga_riscritta_uguale_resta_auto() -> None:
    # 2,58 riscritto come 2.580: lo stesso importo, nessuna correzione.
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[0].prezzo = "2.580"

    assert _valida(bozza).stati == [AUTO] * 5


def test_una_riga_aggiunta_e_rivisto() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe.append(RigaInModifica(testo="PANE", quantita="1", prezzo="1,20"))

    letta = _valida(bozza)

    assert letta.scontrino.righe[5].testo_grezzo == "PANE"
    assert letta.scontrino.righe[5].sconto == Decimal(0)
    assert letta.stati == [AUTO] * 5 + [RIVISTO]


def test_togliendo_una_riga_in_mezzo_le_successive_non_modificate_restano_auto() -> None:
    bozza = bozza_in_modifica(_estratto())
    del bozza.righe[1]
    bozza.righe[2].quantita = "2"  # la quarta riga estratta, ora terza

    letta = _valida(bozza)

    assert [r.testo_grezzo for r in letta.scontrino.righe] == [
        "LATTE PS UHT 1L",
        "PASTA SPAGHETTI 500G",
        "VUOTO A RENDERE",
        "YOGURT BIANCO 2X125G",
    ]
    assert letta.stati == [AUTO, AUTO, RIVISTO, AUTO]


def test_una_riga_a_prezzo_negativo_si_inserisce_com_e() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe.append(RigaInModifica(testo="RESO", quantita="1", prezzo="-3,00"))

    assert _valida(bozza).scontrino.righe[5].prezzo == Decimal("-3.00")


def _non_valida(bozza: Any) -> BozzaNonValida:
    letta = leggi_bozza(bozza)
    assert isinstance(letta, BozzaNonValida), letta
    return letta


def test_quantita_zero_nomina_riga_e_campo() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[2].quantita = "0"

    letta = _non_valida(bozza)

    assert letta.campi == ["riga 3, quantità"]
    assert letta.messaggio == "Da correggere prima di confermare: riga 3, quantità."


def test_data_futura_nomina_la_data() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.data = "2099-01-01"

    assert _non_valida(bozza).campi == ["data"]


def test_prezzo_fuori_dai_limiti_nomina_riga_e_prezzo() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[0].prezzo = "600"

    assert _non_valida(bozza).campi == ["riga 1, prezzo"]


def test_piu_violazioni_si_nominano_tutte_nell_ordine_dei_campi() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.totale = "abc"
    bozza.righe[1].sconto = "9"  # oltre il prezzo della riga: regola dello schema
    bozza.sconti[0].importo = "-1"

    assert _non_valida(bozza).campi == [
        "totale",
        "riga 2, sconto",
        "sconto di scontrino 1, importo",
    ]


def _scrivi(bozza: BozzaInModifica, campo: str, valore: str) -> None:
    match campo.split("."):
        case ["totale"]:
            bozza.totale = valore
        case ["righe", n, nome]:
            setattr(bozza.righe[int(n)], nome, valore)
        case ["sconti", n, nome]:
            setattr(bozza.sconti[int(n)], nome, valore)


@pytest.mark.parametrize(
    ("campo", "valore", "nome"),
    [
        # Numeric(10,3): 0,0004 diventerebbe 0 e fallirebbe la CHECK quantita > 0.
        ("righe.0.quantita", "0,0004", "riga 1, quantità"),
        ("righe.2.quantita", "1,2345", "riga 3, quantità"),
        # Numeric(10,2): 1,999 si salverebbe 2,00 senza dirlo.
        ("righe.0.prezzo", "1,999", "riga 1, prezzo"),
        ("righe.1.sconto", "0,305", "riga 2, sconto"),
        ("totale", "10,091", "totale"),
        ("sconti.0.importo", "0,505", "sconto di scontrino 1, importo"),
    ],
)
def test_piu_decimali_di_quanti_ne_salva_il_database_nominano_il_campo(
    campo: str, valore: str, nome: str
) -> None:
    bozza = bozza_in_modifica(_estratto())
    _scrivi(bozza, campo, valore)

    assert _non_valida(bozza).campi == [nome]


@pytest.mark.parametrize(
    ("campo", "valore"),
    [
        ("righe.0.quantita", "0,001"),
        ("righe.0.quantita", "1,2500"),  # zeri in coda: lo stesso valore
        ("righe.0.prezzo", "2,580"),
        ("totale", "10,090"),
        ("sconti.0.importo", "0,50"),
    ],
)
def test_i_decimali_che_il_database_salva_passano(campo: str, valore: str) -> None:
    bozza = bozza_in_modifica(_estratto())
    _scrivi(bozza, campo, valore)

    _valida(bozza)


def test_i_decimali_in_troppo_si_nominano_insieme_alle_altre_violazioni_nell_ordine() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.totale = "10,091"
    bozza.righe[0].quantita = "0"
    bozza.righe[1].prezzo = "2,411"
    bozza.sconti[0].importo = "-1"

    assert _non_valida(bozza).campi == [
        "totale",
        "riga 1, quantità",
        "riga 2, prezzo",
        "sconto di scontrino 1, importo",
    ]


def test_il_messaggio_non_ripete_i_valori_scritti() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[0].prezzo = "12345"

    assert "12345" not in _non_valida(bozza).messaggio


def test_un_campo_obbligatorio_svuotato_e_mancante() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.totale = ""
    bozza.righe[0].testo = ""
    bozza.righe[3].prezzo = "  "
    bozza.sconti[0].descrizione = ""

    assert _non_valida(bozza).campi == [
        "totale",
        "riga 1, testo",
        "riga 4, prezzo",
        "sconto di scontrino 1, descrizione",
    ]


def test_data_e_ora_svuotate_sono_mancanti_non_un_errore_dello_schema() -> None:
    # Mancano: la conferma lo dirà (data e ora obbligatorie), ma la bozza è valida.
    bozza = bozza_in_modifica(_estratto())
    bozza.data = ""
    bozza.ora = ""

    scontrino = _valida(bozza).scontrino

    assert (scontrino.data, scontrino.ora) == (None, None)


def test_uno_sconto_di_riga_svuotato_vale_zero() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[1].sconto = ""

    letta = _valida(bozza)

    assert letta.scontrino.righe[1].sconto == Decimal(0)
    assert letta.stati[1] == RIVISTO


def test_la_discrepanza_della_bozza_estratta_e_quella_del_dominio() -> None:
    assert discrepanza_della_bozza(bozza_in_modifica(_estratto())) == Decimal(0)


@pytest.mark.parametrize(
    ("modifica", "attesa"),
    [
        (lambda b: setattr(b.righe[0], "prezzo", "3,58"), Decimal("1.00")),
        (lambda b: setattr(b.righe[1], "sconto", "0,11"), Decimal("0.20")),
        (lambda b: setattr(b, "totale", "10,00"), Decimal("0.09")),
        (lambda b: setattr(b.sconti[0], "importo", "1,50"), Decimal("-1.00")),
        (lambda b: b.sconti.clear(), Decimal("0.50")),
        (lambda b: b.righe.pop(0), Decimal("-2.58")),
    ],
    ids=["prezzo", "sconto di riga", "totale", "sconto di scontrino", "sconto tolto", "riga tolta"],
)
def test_la_discrepanza_cambia_dopo_una_modifica(
    modifica: Callable[[BozzaInModifica], object], attesa: Decimal
) -> None:
    bozza = bozza_in_modifica(_estratto())

    modifica(bozza)

    assert discrepanza_della_bozza(bozza) == attesa


def test_la_discrepanza_si_calcola_anche_con_una_violazione_fuori_dagli_importi() -> None:
    # Quantità zero e data futura non toccano la somma: la discrepanza resta visibile.
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[0].quantita = "0"
    bozza.data = "2099-01-01"
    bozza.righe[0].prezzo = "3,58"

    assert discrepanza_della_bozza(bozza) == Decimal("1.00")


@pytest.mark.parametrize("importo", ["", "abc"])
def test_senza_un_importo_leggibile_la_discrepanza_non_si_calcola(importo: str) -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.righe[2].prezzo = importo

    assert discrepanza_della_bozza(bozza) is None


def test_le_righe_si_salvano_con_lo_stato_della_bozza_e_l_estrazione_grezza_resta() -> None:
    estratto = _estratto()
    bozza = bozza_in_modifica(estratto)
    bozza.totale = "10,50"
    bozza.righe[0].prezzo = "2,99"
    letta = _valida(bozza)
    risultato = {
        "estrazione_grezza": _json(),
        "modello": "claude-haiku-5-5",
        "versione_prompt": "scontrino-v3",
        "discrepanza": "0",
        "tentativi": 1,
    }

    salvare = da_salvare(
        letta.scontrino,
        stati=letta.stati,
        user_id=UID,
        receipt_id=RECEIPT_ID,
        risultato=risultato,
        payload={"impronta": "a" * 64},
    )

    assert isinstance(salvare, ScontrinoDaSalvare)
    assert [r["stato"] for r in salvare.righe] == ["rivisto"] + ["auto"] * 4
    assert salvare.righe[0]["prezzo"] == Decimal("2.99")
    assert salvare.receipt["totale"] == Decimal("10.50")
    assert salvare.receipt["estrazione_grezza"]["json"] == _json()


def test_sconti_di_scontrino_corretti_aggiunti_e_tolti() -> None:
    bozza = bozza_in_modifica(_estratto())
    bozza.sconti[0].importo = "0,70"
    bozza.sconti.append(ScontoInModifica(descrizione="BUONO 2", importo="1"))
    del bozza.sconti[0]

    assert [s.model_dump(mode="json") for s in _valida(bozza).scontrino.sconti_scontrino] == [
        {"descrizione": "BUONO 2", "importo": "1"}
    ]
