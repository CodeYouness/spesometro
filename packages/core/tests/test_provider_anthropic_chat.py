"""`ProviderAnthropic.conversa` contro risposte finte di `httpx2` (precisazione dell'ADR 0031)."""

import json
from typing import Any

import pytest
from spesometro_core.provider.anthropic_provider import (
    EFFORT_CHAT,
    MAX_TOKEN_CHAT,
    MODELLO_ANTHROPIC,
    ProviderAnthropic,
    messaggi_anthropic,
)
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.chat import ChiamataTool, DefinizioneTool, MessaggioChat
from spesometro_core.provider.mistral_provider import ProviderMistral
from spesometro_core.provider.selezione import (
    ErroreConfigurazioneProvider,
    crea_provider_chat,
)

TOOL = DefinizioneTool(
    "magazzino",
    "Stato del magazzino",
    {"type": "object", "properties": {"testo": {"type": "string"}}},
)


def _messaggio(contenuto: list[dict[str, Any]], stop_reason: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_finto",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": contenuto,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 800, "output_tokens": 30},
    }


def _corpo(httpx2_mock) -> dict[str, Any]:
    return json.loads(httpx2_mock.get_requests()[-1].content)


async def test_conversa_manda_system_tool_e_parametri_della_chat(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio([{"type": "text", "text": "Ciao"}]))
    messaggi = [
        MessaggioChat("sistema", "Sei un assistente"),
        MessaggioChat("utente", "Cosa mi sta finendo?"),
        MessaggioChat(
            "assistente",
            "Controllo.",
            chiamate_tool=(
                ChiamataTool("c1", "magazzino", '{"testo": ""}'),
                ChiamataTool("c2", "magazzino", '{"testo": "latte"}'),
            ),
        ),
        MessaggioChat("tool", '{"righe": []}', tool_call_id="c1", nome_tool="magazzino"),
        MessaggioChat("tool", '{"righe": [1]}', tool_call_id="c2", nome_tool="magazzino"),
    ]

    risposta = await ProviderAnthropic("chiave-finta").conversa(messaggi, [TOOL])

    corpo = _corpo(httpx2_mock)
    assert corpo["model"] == MODELLO_ANTHROPIC
    assert corpo["max_tokens"] == MAX_TOKEN_CHAT
    assert corpo["output_config"] == {"effort": EFFORT_CHAT} == {"effort": "low"}
    assert corpo["thinking"] == {"type": "disabled"}
    assert corpo["system"] == "Sei un assistente"
    assert corpo["tool_choice"] == {"type": "auto"}
    assert corpo["tools"] == [
        {
            "name": "magazzino",
            "description": "Stato del magazzino",
            "input_schema": {"type": "object", "properties": {"testo": {"type": "string"}}},
        }
    ]
    for vietato in ("temperature", "top_p", "top_k"):
        assert vietato not in corpo
    assert [m["role"] for m in corpo["messages"]] == ["user", "assistant", "user"]
    assistente, risultati = corpo["messages"][1:]
    assert assistente["content"][0] == {"type": "text", "text": "Controllo."}
    assert assistente["content"][1] == {
        "type": "tool_use",
        "id": "c1",
        "name": "magazzino",
        "input": {"testo": ""},
    }
    assert [b["tool_use_id"] for b in risultati["content"]] == ["c1", "c2"]
    assert risultati["content"][1]["content"] == '{"righe": [1]}'
    assert risposta.testo == "Ciao"
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA
    assert (risposta.token_ingresso, risposta.token_uscita) == (800, 30)


async def test_conversa_senza_tool_non_li_offre(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_messaggio([{"type": "text", "text": "Ok"}]))

    await ProviderAnthropic("chiave-finta").conversa([MessaggioChat("utente", "ciao")], [])

    corpo = _corpo(httpx2_mock)
    assert "tools" not in corpo and "tool_choice" not in corpo and "system" not in corpo


async def test_conversa_restituisce_le_tool_call_in_json(httpx2_mock) -> None:
    httpx2_mock.add_response(
        json=_messaggio(
            [
                {"type": "text", "text": "Guardo."},
                {"type": "tool_use", "id": "t1", "name": "magazzino", "input": {"testo": "caffè"}},
                {"type": "tool_use", "id": "t2", "name": "offerte_valide", "input": {}},
            ],
            stop_reason="tool_use",
        )
    )

    risposta = await ProviderAnthropic("chiave-finta").conversa(
        [MessaggioChat("utente", "caffè?")], [TOOL]
    )

    assert risposta.motivo_arresto is MotivoArresto.CHIAMATA_TOOL
    assert [(c.id, c.nome) for c in risposta.chiamate_tool] == [
        ("t1", "magazzino"),
        ("t2", "offerte_valide"),
    ]
    assert json.loads(risposta.chiamate_tool[0].argomenti) == {"testo": "caffè"}
    assert risposta.testo == "Guardo."


def test_argomenti_non_validi_nella_storia_diventano_un_oggetto_vuoto() -> None:
    _, uscita = messaggi_anthropic(
        [
            MessaggioChat("utente", "x"),
            MessaggioChat("assistente", "", chiamate_tool=(ChiamataTool("a", "t", "{rotto"),)),
            MessaggioChat("tool", "errore", tool_call_id="a", nome_tool="t"),
            MessaggioChat("utente", "y"),
        ]
    )
    assert uscita[1]["content"] == [{"type": "tool_use", "id": "a", "name": "t", "input": {}}]
    assert [m["role"] for m in uscita] == ["user", "assistant", "user", "user"]


def test_chat_provider_default_mistral_e_anthropic_selezionabile() -> None:
    chiavi = {"MISTRAL_API_KEY": "m", "ANTHROPIC_API_KEY": "a"}
    assert isinstance(crea_provider_chat(chiavi), ProviderMistral)
    assert isinstance(
        crea_provider_chat(chiavi | {"CHAT_PROVIDER": "anthropic"}), ProviderAnthropic
    )
    with pytest.raises(ErroreConfigurazioneProvider, match="CHAT_PROVIDER"):
        crea_provider_chat(chiavi | {"CHAT_PROVIDER": "openai"})
    with pytest.raises(ErroreConfigurazioneProvider, match="ANTHROPIC_API_KEY"):
        crea_provider_chat({"MISTRAL_API_KEY": "m", "CHAT_PROVIDER": "anthropic"})
