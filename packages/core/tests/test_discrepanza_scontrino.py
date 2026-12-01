"""Guardrail della discrepanza: un solo retry, nella stessa conversazione (spec, passi 5-7)."""

import io
from decimal import Decimal

from PIL import Image
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.base import Turno
from spesometro_core.provider.finto import ProviderFinto, risposta_finta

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
# Righe 6,16 contro totale 5,00: scarto 1,16, che un buono dimenticato spiega.
DISCORDE = {**SCONTRINO, "totale": "5.00"}
CON_BUONO = {
    **DISCORDE,
    "sconti_scontrino": [{"descrizione": "BUONO SCONTO", "importo": "1.16"}],
}


def _foto() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(buffer, format="PNG")
    return buffer.getvalue()


async def test_secondo_turno_con_json_del_primo_somma_e_totale() -> None:
    primo = risposta_finta(DISCORDE)
    provider = ProviderFinto([primo, risposta_finta(CON_BUONO)])

    await estrai_scontrino(provider, _foto())

    prima, seconda = provider.chiamate
    assert prima.turni_precedenti == ()
    assert seconda.immagini == prima.immagini
    assert seconda.prompt == prima.prompt
    assert seconda.schema == prima.schema
    assert seconda.turni_precedenti == (
        Turno("assistant", primo.testo_json),
        Turno("user", "somma 6,16, totale 5,00: cerca righe sconto"),
    )


async def test_il_retry_che_risolve_da_discrepanza_zero_e_due_tentativi() -> None:
    provider = ProviderFinto([risposta_finta(DISCORDE), risposta_finta(CON_BUONO)])

    esito = await estrai_scontrino(provider, _foto())

    assert esito.discrepanza == Decimal("0")
    assert esito.tentativi == 2
    assert len(esito.scontrino.sconti_scontrino) == 1


async def test_discrepanza_che_resta_torna_con_lo_scarto_e_senza_terza_chiamata() -> None:
    ancora_storto = {**SCONTRINO, "totale": "4.00"}
    provider = ProviderFinto([risposta_finta(DISCORDE), risposta_finta(ancora_storto)])

    esito = await estrai_scontrino(provider, _foto())

    assert esito.discrepanza == Decimal("2.16")  # quella del secondo tentativo
    assert esito.tentativi == 2
    assert len(provider.chiamate) == 2


async def test_discrepanza_zero_al_primo_tentativo_non_fa_retry() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])

    esito = await estrai_scontrino(provider, _foto())

    assert esito.tentativi == 1
    assert len(provider.chiamate) == 1


async def test_un_solo_centesimo_di_scarto_fa_scattare_il_retry() -> None:
    un_centesimo = {**SCONTRINO, "totale": "6.15"}
    provider = ProviderFinto([risposta_finta(un_centesimo), risposta_finta(SCONTRINO)])

    esito = await estrai_scontrino(provider, _foto())

    assert esito.tentativi == 2
    assert provider.chiamate[1].turni_precedenti[1].testo == (
        "somma 6,16, totale 6,15: cerca righe sconto"
    )


async def test_costo_e_tempo_sommati_ed_estrazione_grezza_dell_ultimo_tentativo() -> None:
    provider = ProviderFinto(
        [
            risposta_finta(DISCORDE, token_ingresso=10_000, token_uscita=2_000),
            risposta_finta(CON_BUONO, token_ingresso=12_000, token_uscita=3_000),
        ]
    )

    esito = await estrai_scontrino(provider, _foto())

    # (10.000 + 12.000) * 0,10 $/M + (2.000 + 3.000) * 0,50 $/M
    assert esito.costo_usd == Decimal("0.0047")
    assert esito.estrazione_grezza["sconti_scontrino"] == CON_BUONO["sconti_scontrino"]
    assert esito.tempo_s >= 0


async def test_il_secondo_tentativo_e_redatto_e_validato_come_il_primo() -> None:
    ultima = {**SCONTRINO["righe"][-1], "testo_grezzo": "CF RSSMRA80A01H501U"}
    con_cf = {**CON_BUONO, "righe": [*SCONTRINO["righe"][:-1], ultima]}
    provider = ProviderFinto([risposta_finta(DISCORDE), risposta_finta(con_cf)])

    esito = await estrai_scontrino(provider, _foto())

    assert "RSSMRA80A01H501U" not in str(esito.estrazione_grezza)
    assert esito.conteggi_redazione == {"CF": 1}
