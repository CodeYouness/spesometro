"""Logica pura della conferma, senza database (ticket 06).

Dalla bozza (più `risultato` e payload del `Job`) ai valori di `Receipt` e `ReceiptLine`, il
blocco per data o ora mancanti e la decisione «già confermata». Scontrino sintetico.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Scontrino
from spesometro_web.salvataggio.conferma import (
    Bloccata,
    Confermata,
    NonConfermabile,
    Procedi,
    ScontrinoDaSalvare,
    da_salvare,
    decidi,
    messaggio_doppione,
)
from spesometro_web.salvataggio.esecuzione import ChiaveNaturale

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
RECEIPT_ID = uuid.UUID("99999999-8888-7777-6666-555555555555")
IMPRONTA = "a" * 64

GREZZA = {
    "catena": "lidl",
    "data": "2026-11-02",
    "ora": "09:12",
    "totale": "4.89",
    "righe": [
        {"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "2.58"},
        {"testo_grezzo": "BANANE", "quantita": "1.250", "prezzo": "2.31", "sconto": "0.31"},
        {"testo_grezzo": "VUOTO A RENDERE", "quantita": "1", "prezzo": "-0.50"},
    ],
    "sconti_scontrino": [{"descrizione": "BUONO SCONTO ESEMPIO", "importo": "0.50"}],
}


def _risultato(grezza: dict[str, Any] = GREZZA) -> dict[str, Any]:
    return {
        "estrazione_grezza": grezza,
        "modello": "claude-haiku-5-5",
        "versione_prompt": "scontrino-v3",
        "discrepanza": "-1.31",
        "tentativi": 2,
        "costo_usd": "0.0042",
        "esito": "da_confermare",
    }


def _payload() -> dict[str, Any]:
    return {"impronta": IMPRONTA, "percorso": f"{UID}/job"}


def _da_salvare(grezza: dict[str, Any] = GREZZA) -> ScontrinoDaSalvare | Bloccata:
    return da_salvare(
        Scontrino.model_validate(grezza),
        user_id=UID,
        receipt_id=RECEIPT_ID,
        risultato=_risultato(grezza),
        payload=_payload(),
    )


def test_il_receipt_ha_utente_catena_data_e_ora_unite_totale_e_impronta() -> None:
    salvare = _da_salvare()

    assert isinstance(salvare, ScontrinoDaSalvare)
    receipt = salvare.receipt
    assert receipt["id"] == RECEIPT_ID
    assert receipt["user_id"] == UID
    assert receipt["catena"] == "lidl"
    # Data e ora come stampate: nessun fuso.
    assert receipt["data_ora"] == datetime(2026, 11, 2, 9, 12)
    assert receipt["totale"] == Decimal("4.89")
    assert receipt["impronta"] == IMPRONTA


def test_gli_sconti_di_scontrino_sono_descrizione_e_importo_in_json() -> None:
    salvare = _da_salvare()

    assert isinstance(salvare, ScontrinoDaSalvare)
    assert salvare.receipt["sconti_scontrino"] == [
        {"descrizione": "BUONO SCONTO ESEMPIO", "importo": "0.50"}
    ]


def test_l_estrazione_grezza_e_il_json_del_modello_con_modello_prompt_discrepanza_tentativi() -> (
    None
):
    salvare = _da_salvare()

    assert isinstance(salvare, ScontrinoDaSalvare)
    assert salvare.receipt["estrazione_grezza"] == {
        "json": GREZZA,
        "modello": "claude-haiku-5-5",
        "versione_prompt": "scontrino-v3",
        "discrepanza": "-1.31",
        "tentativi": 2,
    }


def test_l_estrazione_grezza_resta_quella_del_modello_anche_se_la_bozza_e_diversa() -> None:
    # Il costo resta nel `Job`; le correzioni non entrano mai nell'`estrazione_grezza`.
    corretto = Scontrino.model_validate({**GREZZA, "totale": "5.00"})

    salvare = da_salvare(
        corretto, user_id=UID, receipt_id=RECEIPT_ID, risultato=_risultato(), payload=_payload()
    )

    assert isinstance(salvare, ScontrinoDaSalvare)
    assert salvare.receipt["totale"] == Decimal("5.00")
    assert salvare.receipt["estrazione_grezza"]["json"]["totale"] == "4.89"
    assert "costo_usd" not in salvare.receipt["estrazione_grezza"]


def test_le_righe_hanno_provenienza_scontrino_auto_e_nessun_prodotto() -> None:
    salvare = _da_salvare()

    assert isinstance(salvare, ScontrinoDaSalvare)
    assert [r["testo_grezzo"] for r in salvare.righe] == [
        "LATTE PS UHT 1L",
        "BANANE",
        "VUOTO A RENDERE",
    ]
    for riga in salvare.righe:
        assert riga["user_id"] == UID
        assert riga["receipt_id"] == RECEIPT_ID
        assert riga["fonte"] == "scontrino"
        assert riga["fonte_id"] == RECEIPT_ID
        assert riga["stato"] == "auto"
        assert riga["product_id"] is None
        # Modello e versione del prompt si leggono da `fonte_id` → `estrazione_grezza`.
        assert set(riga) == {
            "user_id",
            "receipt_id",
            "testo_grezzo",
            "quantita",
            "prezzo",
            "sconto",
            "fonte",
            "fonte_id",
            "stato",
            "product_id",
        }


def test_quantita_prezzo_e_sconto_di_riga_restano_come_estratti_anche_negativi() -> None:
    salvare = _da_salvare()

    assert isinstance(salvare, ScontrinoDaSalvare)
    banane, vuoto = salvare.righe[1], salvare.righe[2]
    assert (banane["quantita"], banane["prezzo"], banane["sconto"]) == (
        Decimal("1.250"),
        Decimal("2.31"),
        Decimal("0.31"),
    )
    assert vuoto["prezzo"] == Decimal("-0.50")
    assert vuoto["sconto"] == Decimal(0)


@pytest.mark.parametrize(
    ("data", "ora", "messaggio"),
    [
        (None, "09:12", "Per confermare servono data e ora: manca la data."),
        ("2026-11-02", None, "Per confermare servono data e ora: manca l'ora."),
        (None, None, "Per confermare servono data e ora: mancano tutte e due."),
    ],
)
def test_senza_data_o_senza_ora_la_conferma_e_bloccata(
    data: str | None, ora: str | None, messaggio: str
) -> None:
    salvare = _da_salvare({**GREZZA, "data": data, "ora": ora})

    assert salvare == Bloccata(messaggio)


@pytest.mark.parametrize(("righe", "bloccata"), [(149, False), (150, True)])
def test_il_massimo_di_righe_conta_anche_gli_sconti(righe: int, bloccata: bool) -> None:
    # Più lo sconto di scontrino: 150 passano, 151 no.
    riga = {"testo_grezzo": "PANE", "quantita": "1", "prezzo": "1.00"}

    salvare = _da_salvare({**GREZZA, "righe": [riga] * righe})

    assert isinstance(salvare, Bloccata) is bloccata
    if bloccata:
        assert salvare == Bloccata(
            "Uno scontrino può avere al massimo 150 righe, sconti compresi, e questo ne ha 151: "
            "togline 1 per confermare."
        )


def test_una_bozza_fuori_dallo_schema_scontrino_e_bloccata() -> None:
    # Una bozza nella pagina non passa per forza dalla validazione: la conferma la ripete.
    fuori = Scontrino.model_validate(GREZZA)
    fuori.righe[0].quantita = Decimal(0)

    salvare = da_salvare(
        fuori, user_id=UID, receipt_id=RECEIPT_ID, risultato=_risultato(), payload=_payload()
    )

    assert salvare == Bloccata("La bozza non è valida: correggila prima di confermare.")


def test_una_bozza_da_confermare_si_conferma() -> None:
    assert decidi("done", _risultato()) == Procedi()


def test_una_bozza_gia_confermata_porta_allo_stesso_receipt() -> None:
    risultato = {**_risultato(), "esito": "confermata", "receipt_id": str(RECEIPT_ID)}

    assert decidi("done", risultato) == Confermata(RECEIPT_ID)


@pytest.mark.parametrize(
    ("stato", "esito"),
    [
        ("pending", None),
        ("running", None),
        ("failed", None),
        ("done", "scartata"),
        ("done", "duplicata"),
        ("done", "scaduta"),
    ],
)
def test_un_job_senza_bozza_da_confermare_non_si_conferma(stato: str, esito: str | None) -> None:
    risultato = None if esito is None else {**_risultato(), "esito": esito}

    assert decidi(stato, risultato) == NonConfermabile()


def test_il_messaggio_del_doppione_dice_data_ora_e_totale_e_cosa_correggere() -> None:
    chiave = ChiaveNaturale(
        catena="lidl", data_ora=datetime(2026, 11, 2, 9, 5), totale=Decimal("1234.5")
    )

    assert messaggio_doppione(chiave) == (
        "Questo scontrino è già salvato: 02/11/2026 09:05, totale 1234,50 €. "
        "Se è un altro scontrino, correggi catena, data, ora o totale."
    )
