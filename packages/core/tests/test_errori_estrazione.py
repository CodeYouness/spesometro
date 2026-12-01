"""Errori tipizzati dell'estrazione: ogni modo di fallire è un errore riconoscibile.

Seam pubblico: `estrai_scontrino` con un `ProviderFinto`. Un fallimento non diventa mai uno
scontrino vuoto; i nuovi tentativi col modello non sono di questo livello (sono del `Job`).
"""

import copy
import io
import json
from decimal import Decimal
from typing import Any

import pytest
from PIL import Image
from spesometro_core.errori_estrazione import (
    ErroreEstrazione,
    OutputNonValido,
    RifiutoDelModello,
    RispostaTroncata,
    Violazione,
)
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_core.riduzione_immagine import (
    FETTE_MAX,
    LATO_MAX_PX,
    ErroreImmagine,
    ErroreScontrinoTroppoLungo,
)

SCONTRINO: dict[str, Any] = {
    "catena": "lidl",
    "data": "2026-11-02",
    "ora": "18:45",
    "totale": "5.55",
    "righe": [
        {"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "2.58"},
        {"testo_grezzo": "PASTA SPAGHETTI 500G", "quantita": "3", "prezzo": "2.97"},
    ],
    "sconti_scontrino": [],
}


def _foto(altezza: int = 600) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (800, altezza), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _con(**modifiche: Any) -> dict[str, Any]:
    scontrino = copy.deepcopy(SCONTRINO)
    scontrino.update(modifiche)
    return scontrino


def _con_dati_personali() -> dict[str, Any]:
    sbagliato = _con(totale="9999.00")
    sbagliato["righe"][0]["testo_grezzo"] = "LATTE **** **** **** 1234"
    sbagliato["sconti_scontrino"] = [{"descrizione": "Carta 987654321 buono", "importo": "0"}]
    return sbagliato


async def test_output_fuori_range_e_un_errore_di_validazione() -> None:
    provider = ProviderFinto([risposta_finta(_con(totale="9999.00"))])

    with pytest.raises(OutputNonValido) as errore:
        await estrai_scontrino(provider, _foto())

    assert isinstance(errore.value, ErroreEstrazione)
    assert Violazione("totale", "less_than_equal") in errore.value.violazioni


async def test_schema_violato_e_un_errore_di_validazione() -> None:
    senza_totale = {k: v for k, v in SCONTRINO.items() if k != "totale"}
    provider = ProviderFinto([risposta_finta({**senza_totale, "campo_inventato": 1})])

    with pytest.raises(OutputNonValido) as errore:
        await estrai_scontrino(provider, _foto())

    assert Violazione("totale", "missing") in errore.value.violazioni
    assert Violazione("campo_inventato", "extra_forbidden") in errore.value.violazioni


async def test_json_non_interpretabile_e_un_errore_di_validazione_senza_json_grezzo() -> None:
    provider = ProviderFinto([risposta_finta("non è json {")])

    with pytest.raises(OutputNonValido) as errore:
        await estrai_scontrino(provider, _foto())

    assert errore.value.json_grezzo is None
    assert errore.value.violazioni == (Violazione("", "json_invalid"),)


async def test_rifiuto_del_modello_non_e_uno_scontrino_vuoto() -> None:
    provider = ProviderFinto(
        [risposta_finta("Non posso aiutarti.", motivo_arresto=MotivoArresto.RIFIUTO)]
    )

    with pytest.raises(RifiutoDelModello) as errore:
        await estrai_scontrino(provider, _foto())

    assert isinstance(errore.value, ErroreEstrazione)
    assert errore.value.json_grezzo is None


async def test_risposta_troncata_per_max_tokens() -> None:
    parziale = json.dumps(SCONTRINO)[:60]
    provider = ProviderFinto([risposta_finta(parziale, motivo_arresto=MotivoArresto.TRONCATA)])

    with pytest.raises(RispostaTroncata) as errore:
        await estrai_scontrino(provider, _foto())

    assert isinstance(errore.value, ErroreEstrazione)
    assert errore.value.json_grezzo is None


@pytest.mark.parametrize(
    ("motivo", "atteso"),
    [
        (MotivoArresto.TRONCATA, RispostaTroncata),
        (MotivoArresto.RIFIUTO, RifiutoDelModello),
    ],
)
async def test_il_motivo_di_arresto_prevale_su_un_json_che_sembra_valido(
    motivo: MotivoArresto, atteso: type[ErroreEstrazione]
) -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO, motivo_arresto=motivo)])

    with pytest.raises(atteso) as errore:
        await estrai_scontrino(provider, _foto())

    assert errore.value.json_grezzo == SCONTRINO


async def test_json_grezzo_redatto_e_costo_dentro_l_errore() -> None:
    provider = ProviderFinto(
        [risposta_finta(_con_dati_personali(), token_ingresso=10_000, token_uscita=2_000)]
    )

    with pytest.raises(OutputNonValido) as errore:
        await estrai_scontrino(provider, _foto())

    grezzo = errore.value.json_grezzo
    assert grezzo is not None
    assert grezzo["righe"][0]["testo_grezzo"] == "LATTE [PAN]"  # type: ignore[index,call-overload]
    assert errore.value.costo_usd == Decimal("0.002")  # 10.000 * 0,10 + 2.000 * 0,50 per milione
    assert errore.value.tentativi == 1


@pytest.mark.parametrize(
    ("motivo", "tipo"),
    [(MotivoArresto.RIFIUTO, RifiutoDelModello), (MotivoArresto.TRONCATA, RispostaTroncata)],
)
async def test_il_costo_c_e_anche_per_rifiuto_e_troncamento(
    motivo: MotivoArresto, tipo: type[ErroreEstrazione]
) -> None:
    provider = ProviderFinto(
        [risposta_finta("x", token_ingresso=10_000, token_uscita=2_000, motivo_arresto=motivo)]
    )

    with pytest.raises(tipo) as errore:
        await estrai_scontrino(provider, _foto())

    assert errore.value.costo_usd == Decimal("0.002")


async def test_valori_redatti_assenti_da_messaggio_e_rappresentazione_dell_errore() -> None:
    provider = ProviderFinto([risposta_finta(_con_dati_personali())])

    with pytest.raises(OutputNonValido) as errore:
        await estrai_scontrino(provider, _foto())

    # Messaggio, rappresentazione, JSON grezzo e ogni causa o contesto collegato.
    visibile = [
        str(errore.value),
        repr(errore.value),
        repr(errore.value.__cause__),
        repr(errore.value.__context__),
        json.dumps(errore.value.json_grezzo),
    ]
    for testo in visibile:
        assert "1234" not in testo
        assert "987654321" not in testo
    assert errore.value.__suppress_context__


async def test_il_valore_non_valido_del_modello_non_compare_nel_messaggio() -> None:
    provider = ProviderFinto([risposta_finta(_con(totale="9999.77"))])

    with pytest.raises(OutputNonValido) as errore:
        await estrai_scontrino(provider, _foto())

    assert "9999.77" not in str(errore.value)
    assert "9999.77" not in repr(errore.value)
    assert "totale" in str(errore.value)


async def test_nessun_nuovo_tentativo_col_modello_per_questi_errori() -> None:
    provider = ProviderFinto([risposta_finta(_con(totale="9999.00")), risposta_finta(SCONTRINO)])

    with pytest.raises(OutputNonValido):
        await estrai_scontrino(provider, _foto())

    assert len(provider.chiamate) == 1


async def test_scontrino_oltre_le_fette_massime_rifiutato_senza_chiamare_il_provider() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])
    altissima = _foto(altezza=(FETTE_MAX + 2) * LATO_MAX_PX)

    with pytest.raises(ErroreScontrinoTroppoLungo):
        await estrai_scontrino(provider, altissima)

    assert provider.chiamate == []


async def test_file_che_non_e_un_immagine_rifiutato_senza_chiamare_il_provider() -> None:
    provider = ProviderFinto([risposta_finta(SCONTRINO)])

    with pytest.raises(ErroreImmagine, match="non è un'immagine"):
        await estrai_scontrino(provider, b"%PDF-1.7 non sono pixel")

    assert provider.chiamate == []


async def test_un_errore_del_servizio_arriva_a_chi_chiama_senza_essere_trasformato() -> None:
    originale = ConnectionError("rete caduta")
    provider = ProviderFinto([originale])

    with pytest.raises(ConnectionError) as errore:
        await estrai_scontrino(provider, _foto())

    assert errore.value is originale
