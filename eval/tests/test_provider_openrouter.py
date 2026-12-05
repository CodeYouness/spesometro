"""`ProviderOpenRouter` (solo eval) contro risposte finte di `httpx2`."""

import json
from typing import Any

import pytest
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.scontrino import json_schema_scontrino
from spesometro_eval.provider_openrouter import (
    URL_OPENROUTER,
    ErroreOpenRouter,
    ProviderOpenRouter,
    nome_modello,
)

JPEG = b"\xff\xd8\xff-finta"


def _completamento(testo: str = "{}", finish_reason: str = "stop") -> dict[str, Any]:
    return {
        "id": "gen-finto",
        "model": "google/gemini-finto",
        "choices": [
            {"message": {"role": "assistant", "content": testo}, "finish_reason": finish_reason}
        ],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 50},
    }


async def test_la_richiesta_chiede_json_schema_e_niente_raccolta_dati(httpx2_mock) -> None:
    httpx2_mock.add_response(url=URL_OPENROUTER, json=_completamento('{"a": 1}'))

    risposta = await ProviderOpenRouter("chiave-finta", "google/gemini-finto").genera(
        [JPEG], "p", json_schema_scontrino()
    )

    richiesta = httpx2_mock.get_requests()[-1]
    corpo = json.loads(richiesta.content)
    assert richiesta.headers["Authorization"] == "Bearer chiave-finta"
    assert corpo["model"] == "google/gemini-finto"
    assert corpo["response_format"]["json_schema"]["strict"] is True
    assert corpo["provider"]["data_collection"] == "deny"
    assert corpo["provider"]["zdr"] is True
    assert corpo["messages"][0]["content"][1]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )
    assert risposta.testo_json == '{"a": 1}'
    assert risposta.modello == "google--gemini-finto"
    assert (risposta.token_ingresso, risposta.token_uscita) == (1000, 50)
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA


async def test_per_openai_ogni_campo_e_obbligatorio(httpx2_mock) -> None:
    httpx2_mock.add_response(url=URL_OPENROUTER, json=_completamento())
    httpx2_mock.add_response(url=URL_OPENROUTER, json=_completamento())

    await ProviderOpenRouter("k", "openai/gpt-finto").genera([], "p", json_schema_scontrino())
    await ProviderOpenRouter("k", "google/gemini-finto").genera([], "p", json_schema_scontrino())

    openai, google = (
        json.loads(r.content)["response_format"]["json_schema"]["schema"]
        for r in httpx2_mock.get_requests()
    )
    assert set(openai["required"]) == set(openai["properties"])
    riga = openai["$defs"]["RigaScontrino"]
    assert set(riga["required"]) == set(riga["properties"])
    assert "sconti_scontrino" not in google["required"]


async def test_un_429_si_riprova_poi_riesce(httpx2_mock, monkeypatch) -> None:
    async def _subito(_: float) -> None:
        return None

    monkeypatch.setattr("spesometro_eval.provider_openrouter.asyncio.sleep", _subito)
    httpx2_mock.add_response(url=URL_OPENROUTER, status_code=429, text="lento")
    httpx2_mock.add_response(url=URL_OPENROUTER, json=_completamento())

    risposta = await ProviderOpenRouter("k", "qwen/qwen-finto").genera([], "p", {"type": "object"})

    assert risposta.modello == "qwen--qwen-finto"
    assert len(httpx2_mock.get_requests()) == 2


async def test_un_400_e_un_errore_senza_la_chiave(httpx2_mock) -> None:
    httpx2_mock.add_response(url=URL_OPENROUTER, status_code=400, text="schema non supportato")

    with pytest.raises(ErroreOpenRouter, match="HTTP 400") as errore:
        await ProviderOpenRouter("segreta", "x/y").genera([], "p", {"type": "object"})

    assert "segreta" not in str(errore.value)


def test_il_nome_del_modello_non_ha_sottocartelle() -> None:
    assert nome_modello("google/gemini-x") == "google--gemini-x"


def test_il_prezzo_si_legge_dall_elenco_di_openrouter(httpx2_mock) -> None:
    from decimal import Decimal

    from spesometro_core.provider.listino import LISTINO, costo_usd
    from spesometro_eval.provider_openrouter import URL_MODELLI, registra_prezzo

    httpx2_mock.add_response(
        url=URL_MODELLI,
        json={
            "data": [
                {
                    "id": "google/gemini-finto",
                    "pricing": {"prompt": "0.0000002", "completion": "0.000001"},
                }
            ]
        },
    )
    try:
        registra_prezzo("google/gemini-finto")
        assert costo_usd("google--gemini-finto", 1_000_000, 1_000_000) == Decimal("1.2")
    finally:
        LISTINO.pop("google--gemini-finto", None)
