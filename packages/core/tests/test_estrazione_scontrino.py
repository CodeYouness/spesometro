"""Estrazione di uno scontrino: seam pubblico `estrai_scontrino` con un `ProviderFinto`.

Le immagini sono generate al volo con Pillow: mai foto reali (ADR 0011).
"""

import io
import json
from decimal import Decimal

import pytest
from PIL import Image
from spesometro_core.estrazione_scontrino import (
    PROMPT_SCONTRINO,
    VERSIONE_PROMPT,
    estrai_scontrino,
)
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_core.riduzione_immagine import LATO_MAX_PX, fette_scontrino
from spesometro_core.scontrino import json_schema_scontrino

SCONTRINO = {
    "catena": "lidl",
    "data": "2026-11-02",
    "ora": "18:45",
    "totale": "6.16",
    "righe": [
        {"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "2.58"},
        {"testo_grezzo": "PASTA SPAGHETTI 500G", "quantita": "3", "prezzo": "2.97"},
        {"testo_grezzo": "VUOTO A RENDERE", "quantita": "1", "prezzo": "-0.50"},
        {"testo_grezzo": "BANANE", "quantita": "1.250", "prezzo": "1.60", "sconto": "0.49"},
    ],
    "sconti_scontrino": [],
}


def _foto(altezza: int = 600) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (800, altezza), "white").save(buffer, format="PNG")
    return buffer.getvalue()


async def test_estrazione_riuscita_al_primo_tentativo() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])

    esito = await estrai_scontrino(provider, _foto())

    assert esito.scontrino.catena == "lidl"
    assert esito.scontrino.totale == Decimal("6.16")
    assert len(esito.scontrino.righe) == 4
    assert esito.discrepanza == Decimal("0")
    assert esito.tentativi == 1
    assert len(provider.chiamate) == 1


async def test_la_discrepanza_dell_esito_e_quella_calcolata_dalla_funzione_esistente() -> None:
    sbagliato = {**SCONTRINO, "totale": "4.00"}
    # La discrepanza fa scattare il retry (ticket 03): la seconda risposta ripete lo stesso errore.
    provider = ProviderFinto([risposta_finta(sbagliato), risposta_finta(sbagliato)])
    esito = await estrai_scontrino(provider, _foto())

    assert esito.discrepanza == Decimal("2.16")  # righe 6,16 contro totale 4,00


async def test_estrazione_grezza_con_modello_e_versione_del_prompt() -> None:
    esito = await estrai_scontrino(
        ProviderFinto([risposta_finta(SCONTRINO, modello="claude-haiku-5-5")]), _foto()
    )

    assert esito.estrazione_grezza == SCONTRINO
    assert esito.modello == "claude-haiku-5-5"
    assert esito.versione_prompt == VERSIONE_PROMPT == "scontrino-v2"


async def test_la_redazione_precede_la_validazione_e_i_valori_tolti_non_compaiono_nell_esito() -> (
    None
):
    con_pan = json.loads(json.dumps(SCONTRINO))
    con_pan["righe"][0]["testo_grezzo"] = "LATTE PS UHT 1L **** **** **** 1234"
    con_pan["sconti_scontrino"] = [{"descrizione": "Carta 987654321 buono", "importo": "0"}]

    esito = await estrai_scontrino(ProviderFinto([risposta_finta(con_pan)]), _foto())

    visibile = json.dumps(esito.estrazione_grezza) + esito.scontrino.model_dump_json()
    assert "1234" not in visibile
    assert "987654321" not in visibile
    assert esito.scontrino.righe[0].testo_grezzo == "LATTE PS UHT 1L [PAN]"
    assert esito.conteggi_redazione == {"PAN": 1, "FIDELITY": 1}


async def test_senza_dati_personali_i_conteggi_della_redazione_sono_vuoti() -> None:
    esito = await estrai_scontrino(ProviderFinto([risposta_finta(SCONTRINO)]), _foto())

    assert esito.conteggi_redazione == {}


async def test_costo_dai_token_con_il_listino_e_tempo_presenti_nell_esito() -> None:
    provider = ProviderFinto(
        [
            risposta_finta(
                SCONTRINO, modello="claude-haiku-5-5", token_ingresso=10_000, token_uscita=2_000
            )
        ]
    )

    esito = await estrai_scontrino(provider, _foto())

    # 10.000 * 0,10 $/M + 2.000 * 0,50 $/M
    assert esito.costo_usd == Decimal("0.002")
    assert esito.tempo_s >= 0
    assert isinstance(esito.tempo_s, float)


async def test_al_provider_arrivano_le_fette_in_ordine_prompt_e_schema_interi() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])
    foto = _foto(altezza=3 * LATO_MAX_PX)  # più alta di 1540 px: più fette

    await estrai_scontrino(provider, foto)

    (chiamata,) = provider.chiamate
    attese = [f.jpeg for f in fette_scontrino(foto)]
    assert len(attese) > 1
    assert list(chiamata.immagini) == attese
    assert chiamata.prompt == PROMPT_SCONTRINO
    assert chiamata.schema == json_schema_scontrino()
    assert chiamata.turni_precedenti == ()


async def test_scontrino_basso_arriva_come_una_fetta_sola() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])

    await estrai_scontrino(provider, _foto(altezza=600))

    assert len(provider.chiamate[0].immagini) == 1


async def test_il_motivo_di_arresto_della_risposta_e_nell_esito() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])

    esito = await estrai_scontrino(provider, _foto())

    assert esito.motivo_arresto is MotivoArresto.COMPLETA


async def test_il_provider_finto_senza_risposte_programmate_fallisce_chiaramente() -> None:
    with pytest.raises(AssertionError, match="risposte programmate"):
        await estrai_scontrino(ProviderFinto([]), _foto())
