"""Logica pura del `Job` di estrazione, senza database: il `risultato` e i messaggi della pagina.

L'esito d'estrazione è prodotto dalla funzione vera con un `ProviderFinto` e un'immagine
generata al volo: mai foto reali (ADR 0011).
"""

import io
import json
from datetime import datetime
from decimal import Decimal

import pytest
from PIL import Image
from spesometro_core.estrazione_scontrino import VERSIONE_PROMPT, estrai_scontrino
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_web.salvataggio.esecuzione import EsitoBozza, risultato_estrazione
from spesometro_web.salvataggio.letture import ScontrinoSalvato
from spesometro_web.salvataggio.pagina_job import messaggio_job

SCONTRINO = {
    "catena": "lidl",
    "data": "2026-11-02",
    "ora": "18:45",
    "totale": "5.55",
    "righe": [
        {"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "2.58"},
        # Una tessera fedeltà finita per errore nel testo: la redazione la toglie.
        {"testo_grezzo": "PASTA CARTA 4111111111111111", "quantita": "3", "prezzo": "2.97"},
    ],
    "sconti_scontrino": [],
}
PAN = "4111111111111111"


def _foto() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(buffer, format="PNG")
    return buffer.getvalue()


async def _esito(*risposte: dict) -> object:
    provider = ProviderFinto([risposta_finta(r) for r in risposte])
    return await estrai_scontrino(provider, _foto())


async def test_il_risultato_porta_estrazione_modello_prompt_discrepanza_tentativi_costo() -> None:
    esito = await _esito(SCONTRINO)

    risultato = risultato_estrazione(esito)

    assert risultato["esito"] == "da_confermare"
    assert risultato["modello"] == "claude-haiku-5-5"
    assert risultato["versione_prompt"] == VERSIONE_PROMPT
    assert risultato["discrepanza"] == "0.00"
    assert risultato["tentativi"] == 1
    assert Decimal(risultato["costo_usd"]) > 0
    assert risultato["estrazione_grezza"]["catena"] == "lidl"
    assert risultato["estrazione_grezza"]["totale"] == "5.55"
    assert len(risultato["estrazione_grezza"]["righe"]) == 2


async def test_la_discrepanza_e_i_tentativi_sono_quelli_dell_estrazione() -> None:
    sbagliato = {**SCONTRINO, "totale": "4.55"}
    esito = await _esito(sbagliato, sbagliato)

    risultato = risultato_estrazione(esito)

    assert risultato["discrepanza"] == "1.00"
    assert risultato["tentativi"] == 2


async def test_nessun_valore_non_redatto_nel_risultato_ed_e_json() -> None:
    risultato = risultato_estrazione(await _esito(SCONTRINO))

    testo = json.dumps(risultato)  # va in una colonna JSONB così com'è

    assert PAN not in testo


def test_gli_esiti_della_bozza() -> None:
    assert [e.value for e in EsitoBozza] == [
        "da_confermare",
        "confermata",
        "scartata",
        "duplicata",
        "scaduta",
    ]


# --- Messaggi della pagina del `Job`: uno per stato ed esito -------------------------------

SALVATO = ScontrinoSalvato(data_ora=datetime(2026, 11, 2, 18, 45), totale=Decimal("11.40"))


@pytest.mark.parametrize(
    ("stato", "esito", "atteso"),
    [
        ("pending", None, "Estrazione in attesa"),
        ("running", None, "Estrazione in corso"),
        ("failed", None, "Estrazione non riuscita: riprova con un'altra foto."),
        ("done", "confermata", "Scontrino confermato e salvato."),
        ("done", "scartata", "Bozza scartata."),
        ("done", "scaduta", "Bozza scaduta: non è stata confermata entro 7 giorni."),
    ],
)
def test_un_messaggio_per_ogni_stato_ed_esito(stato: str, esito: str | None, atteso: str) -> None:
    assert messaggio_job(stato, esito) == atteso


def test_il_doppione_dice_data_e_totale_dello_scontrino_gia_salvato() -> None:
    assert messaggio_job("done", "duplicata", SALVATO) == (
        "Questo scontrino è già salvato: 02/11/2026 18:45, totale 11,40 €."
    )


def test_il_doppione_senza_lo_scontrino_salvato_lo_dice_comunque() -> None:
    assert messaggio_job("done", "duplicata") == "Questo scontrino è già salvato."


def test_una_bozza_da_confermare_non_ha_messaggio_ma_la_bozza() -> None:
    assert messaggio_job("done", "da_confermare") is None
