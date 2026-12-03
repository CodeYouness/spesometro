"""`ProviderAnthropic` contro risposte finte di `httpx2` (gli SDK Anthropic usano `httpx2`)."""

import base64
import json
from typing import Any

import pytest
from spesometro_core.matching_modello import json_schema_risposta_matching
from spesometro_core.provider.anthropic_provider import (
    EFFORT,
    MAX_TOKEN,
    MODELLO_ANTHROPIC,
    TIMEOUT_S,
    ProviderAnthropic,
)
from spesometro_core.provider.base import MotivoArresto, Turno
from spesometro_core.scontrino import json_schema_scontrino

JPEG_A = b"\xff\xd8\xff-prima"
JPEG_B = b"\xff\xd8\xff-seconda"


def _messaggio(
    testo: str = "{}", stop_reason: str = "end_turn", contenuto: list | None = None
) -> dict[str, Any]:
    return {
        "id": "msg_finto",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": contenuto
        if contenuto is not None
        else [
            {"type": "thinking", "thinking": "", "signature": "firma"},
            {"type": "text", "text": testo},
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1234, "output_tokens": 56},
    }


def _corpo(httpx2_mock) -> dict[str, Any]:
    return json.loads(httpx2_mock.get_requests()[-1].content)


async def test_la_richiesta_ha_i_parametri_decisi_dalla_spec(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio())
    schema = json_schema_scontrino()

    await ProviderAnthropic("chiave-finta").genera([JPEG_A, JPEG_B], "prompt di prova", schema)

    corpo = _corpo(httpx2_mock)
    assert corpo["model"] == MODELLO_ANTHROPIC == "claude-haiku-5-5"
    assert corpo["max_tokens"] == MAX_TOKEN == 16000
    assert EFFORT == "medium"
    assert corpo["output_config"]["effort"] == "medium"
    assert corpo["output_config"]["format"]["type"] == "json_schema"
    for vietato in ("temperature", "top_p", "top_k", "thinking", "output_format", "stream"):
        assert vietato not in corpo


async def test_lo_schema_inviato_e_adattato_e_quello_chiamante_resta_intero(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio())
    schema = json_schema_scontrino()

    await ProviderAnthropic("chiave-finta").genera([JPEG_A], "p", schema)

    inviato = _corpo(httpx2_mock)["output_config"]["format"]["schema"]
    assert "minimum" not in json.dumps(inviato)
    assert inviato["additionalProperties"] is False
    assert "minimum" in json.dumps(schema)  # chi chiama passa sempre lo schema intero


async def test_immagini_in_ordine_e_prima_del_testo(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio())

    await ProviderAnthropic("chiave-finta").genera([JPEG_A, JPEG_B], "prompt di prova", {})

    (messaggio,) = _corpo(httpx2_mock)["messages"]
    assert messaggio["role"] == "user"
    *immagini, testo = messaggio["content"]
    assert [i["type"] for i in immagini] == ["image", "image"]
    assert all(i["source"]["media_type"] == "image/jpeg" for i in immagini)
    assert [base64.b64decode(i["source"]["data"]) for i in immagini] == [JPEG_A, JPEG_B]
    assert testo == {"type": "text", "text": "prompt di prova"}


async def test_senza_immagini_manda_solo_il_prompt(httpx2_mock) -> None:
    # Il modello di testo del matching chiama il `Provider` con `immagini=[]`.
    httpx2_mock.add_response(json=_messaggio('{"righe": []}'))

    risposta = await ProviderAnthropic("chiave-finta").genera(
        [], "prompt di prova", json_schema_risposta_matching()
    )

    corpo = _corpo(httpx2_mock)
    (messaggio,) = corpo["messages"]
    assert messaggio == {"role": "user", "content": [{"type": "text", "text": "prompt di prova"}]}
    assert corpo["output_config"]["format"]["type"] == "json_schema"
    assert corpo["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert risposta.testo_json == '{"righe": []}'
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA


async def test_i_turni_precedenti_seguono_la_richiesta_iniziale(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio())
    turni = [Turno("assistant", '{"totale": "1"}'), Turno("user", "Somma 2, totale 1: riprova")]

    await ProviderAnthropic("chiave-finta").genera([JPEG_A], "p", {}, turni)

    messaggi = _corpo(httpx2_mock)["messages"]
    assert [m["role"] for m in messaggi] == ["user", "assistant", "user"]
    assert messaggi[1]["content"] == '{"totale": "1"}'
    assert messaggi[2]["content"] == "Somma 2, totale 1: riprova"


async def test_la_risposta_ha_json_modello_token_e_motivo(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio('{"a": 1}'))

    risposta = await ProviderAnthropic("chiave-finta").genera([JPEG_A], "p", {})

    # Il blocco `thinking` iniziale non è il JSON: si legge il blocco di testo.
    assert risposta.testo_json == '{"a": 1}'
    assert risposta.modello == "claude-haiku-5-5"
    assert (risposta.token_ingresso, risposta.token_uscita) == (1234, 56)
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA


@pytest.mark.parametrize(
    ("stop_reason", "atteso"),
    [
        ("end_turn", MotivoArresto.COMPLETA),
        ("stop_sequence", MotivoArresto.COMPLETA),
        ("max_tokens", MotivoArresto.TRONCATA),
        ("model_context_window_exceeded", MotivoArresto.TRONCATA),
        ("refusal", MotivoArresto.RIFIUTO),
        ("pause_turn", MotivoArresto.ALTRO),
    ],
)
async def test_il_motivo_di_arresto_e_normalizzato(
    httpx2_mock, stop_reason: str, atteso: MotivoArresto
) -> None:
    httpx2_mock.add_response(json=_messaggio("{}", stop_reason))

    risposta = await ProviderAnthropic("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.motivo_arresto is atteso


async def test_un_rifiuto_senza_testo_da_testo_vuoto_e_non_un_errore(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio(stop_reason="refusal", contenuto=[]))

    risposta = await ProviderAnthropic("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.testo_json == ""
    assert risposta.motivo_arresto is MotivoArresto.RIFIUTO


async def test_retry_su_429_affidato_all_sdk(httpx2_mock) -> None:
    errore = {"type": "error", "error": {"type": "rate_limit_error", "message": "troppe"}}
    httpx2_mock.add_response(status_code=429, headers={"retry-after-ms": "1"}, json=errore)
    httpx2_mock.add_response(json=_messaggio('{"ok": true}'))

    risposta = await ProviderAnthropic("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.testo_json == '{"ok": true}'
    assert len(httpx2_mock.get_requests()) == 2


def test_timeout_e_retry_dell_sdk_sono_quelli_della_spec() -> None:
    client = ProviderAnthropic("chiave-finta").client

    assert TIMEOUT_S == 60.0
    assert client.timeout == 60.0
    assert client.max_retries == 2
