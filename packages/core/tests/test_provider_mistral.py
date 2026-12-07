"""`ProviderMistral` contro risposte finte di `httpx2` (l'SDK Mistral usa `httpx2`)."""

import base64
import json
from typing import Any

import pytest
from spesometro_core.matching_modello import json_schema_risposta_matching
from spesometro_core.provider.base import MotivoArresto, Turno
from spesometro_core.provider.listino import costo_usd
from spesometro_core.provider.mistral_provider import (
    MODELLO_MISTRAL,
    TEMPERATURA,
    TIMEOUT_MS,
    ProviderMistral,
)
from spesometro_core.scontrino import json_schema_scontrino

JPEG_A = b"\xff\xd8\xff-prima"
JPEG_B = b"\xff\xd8\xff-seconda"


def _completamento(
    testo: Any = "{}", finish_reason: str = "stop", modello: str = "mistral-small-2603"
) -> dict[str, Any]:
    return {
        "id": "cmpl-finto",
        "object": "chat.completion",
        "model": modello,
        "created": 1,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": testo},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"prompt_tokens": 1234, "completion_tokens": 56, "total_tokens": 1290},
    }


def _corpo(httpx2_mock) -> dict[str, Any]:
    return json.loads(httpx2_mock.get_requests()[-1].content)


async def test_la_richiesta_ha_i_parametri_decisi_dalla_spec(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento())

    await ProviderMistral("chiave-finta").genera([JPEG_A], "p", json_schema_scontrino())

    corpo = _corpo(httpx2_mock)
    assert corpo["model"] == MODELLO_MISTRAL == "mistral-small-2603"
    assert corpo["temperature"] == TEMPERATURA == 0
    formato = corpo["response_format"]
    assert formato["type"] == "json_schema"
    assert formato["json_schema"]["strict"] is True
    assert formato["json_schema"]["schema"]["additionalProperties"] is False
    assert "minimum" not in json.dumps(formato)


async def test_lo_schema_del_chiamante_resta_intero(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento())
    schema = json_schema_scontrino()

    await ProviderMistral("chiave-finta").genera([JPEG_A], "p", schema)

    assert "minimum" in json.dumps(schema)


async def test_immagini_come_data_url_in_ordine_e_prompt(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento())

    await ProviderMistral("chiave-finta").genera([JPEG_A, JPEG_B], "prompt di prova", {})

    (messaggio,) = _corpo(httpx2_mock)["messages"]
    assert messaggio["role"] == "user"
    testo, *immagini = messaggio["content"]
    assert testo == {"type": "text", "text": "prompt di prova"}
    prefisso = "data:image/jpeg;base64,"
    urls = [
        i["image_url"] if isinstance(i["image_url"], str) else i["image_url"]["url"]
        for i in immagini
    ]
    assert all(u.startswith(prefisso) for u in urls)
    assert [base64.b64decode(u.removeprefix(prefisso)) for u in urls] == [JPEG_A, JPEG_B]


async def test_senza_immagini_manda_solo_il_prompt(httpx2_mock) -> None:
    # Il modello di testo del matching chiama il `Provider` con `immagini=[]`.
    httpx2_mock.add_response(json=_completamento('{"righe": []}'))

    risposta = await ProviderMistral("chiave-finta").genera(
        [], "prompt di prova", json_schema_risposta_matching()
    )

    corpo = _corpo(httpx2_mock)
    (messaggio,) = corpo["messages"]
    assert messaggio == {"role": "user", "content": [{"type": "text", "text": "prompt di prova"}]}
    assert corpo["response_format"]["json_schema"]["strict"] is True
    assert corpo["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
    assert risposta.testo_json == '{"righe": []}'
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA


async def test_i_turni_precedenti_seguono_la_richiesta_iniziale(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento())
    turni = [Turno("assistant", '{"totale": "1"}'), Turno("user", "Somma 2, totale 1: riprova")]

    await ProviderMistral("chiave-finta").genera([JPEG_A], "p", {}, turni)

    messaggi = _corpo(httpx2_mock)["messages"]
    assert [m["role"] for m in messaggi] == ["user", "assistant", "user"]
    assert messaggi[1]["content"] == '{"totale": "1"}'
    assert messaggi[2]["content"] == "Somma 2, totale 1: riprova"


async def test_la_risposta_ha_json_modello_token_e_motivo(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento('{"a": 1}'))

    risposta = await ProviderMistral("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.testo_json == '{"a": 1}'
    assert risposta.modello == "mistral-small-2603"
    assert (risposta.token_ingresso, risposta.token_uscita) == (1234, 56)
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA


async def test_contenuto_a_blocchi_viene_unito(httpx2_mock) -> None:
    blocchi = [{"type": "text", "text": '{"a":'}, {"type": "text", "text": " 1}"}]
    httpx2_mock.add_response(json=_completamento(blocchi))

    risposta = await ProviderMistral("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.testo_json == '{"a": 1}'


@pytest.mark.parametrize(
    ("finish_reason", "atteso"),
    [
        ("stop", MotivoArresto.COMPLETA),
        ("length", MotivoArresto.TRONCATA),
        ("model_length", MotivoArresto.TRONCATA),
        ("error", MotivoArresto.ALTRO),
        ("tool_calls", MotivoArresto.ALTRO),  # solo `conversa` lo distingue
    ],
)
async def test_il_motivo_di_arresto_e_normalizzato(
    httpx2_mock, finish_reason: str, atteso: MotivoArresto
) -> None:
    httpx2_mock.add_response(json=_completamento("{}", finish_reason))

    risposta = await ProviderMistral("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.motivo_arresto is atteso


async def test_retry_su_429_affidato_all_sdk(httpx2_mock) -> None:
    httpx2_mock.add_response(
        status_code=429, headers={"retry-after-ms": "1"}, json={"message": "troppe"}
    )
    httpx2_mock.add_response(json=_completamento('{"ok": true}'))

    risposta = await ProviderMistral("chiave-finta").genera([JPEG_A], "p", {})

    assert risposta.testo_json == '{"ok": true}'
    assert len(httpx2_mock.get_requests()) == 2


def test_timeout_della_spec() -> None:
    assert TIMEOUT_MS == 60_000


def test_il_listino_mistral_da_il_costo() -> None:
    # 0,15 $/Mtok in ingresso, 0,60 $/Mtok in uscita.
    assert str(costo_usd("mistral-small-2603", 1_000_000, 1_000_000)) == "0.75"
