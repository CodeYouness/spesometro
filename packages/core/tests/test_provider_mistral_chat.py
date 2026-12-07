"""`ProviderMistral.conversa` e `.incorpora` contro risposte finte di `httpx2` (ADR 0031), più
i finti scriptabili della chat."""

import json
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.chat import (
    BLOCCO_EMBEDDING,
    ChiamataTool,
    DefinizioneTool,
    MessaggioChat,
)
from spesometro_core.provider.finto import (
    IncorporatoreFinto,
    ProviderChatFinto,
    risposta_testo,
    risposta_tool,
    vettore_finto,
)
from spesometro_core.provider.listino import costo_usd
from spesometro_core.provider.mistral_provider import (
    MODELLO_EMBEDDING,
    MODELLO_MISTRAL,
    ProviderMistral,
)

TOOL = DefinizioneTool(
    "magazzino",
    "Stato del magazzino",
    {"type": "object", "properties": {"testo": {"type": "string"}}},
)


def _completamento(
    contenuto: Any = "Ciao", *, tool_calls: list[dict[str, Any]] | None = None, finish="stop"
) -> dict[str, Any]:
    return {
        "id": "cmpl-finto",
        "object": "chat.completion",
        "model": "mistral-small-2603",
        "created": 1,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": contenuto, "tool_calls": tool_calls},
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940},
    }


def _embedding(n: int, *, inizio: int = 0, token: int = 7) -> dict[str, Any]:
    return {
        "id": "emb-finto",
        "object": "list",
        "model": "mistral-embed-2312",
        "data": [
            {"object": "embedding", "embedding": [float(inizio + i), 0.5], "index": i}
            for i in reversed(range(n))  # fuori ordine: conta `index`
        ],
        "usage": {"prompt_tokens": token, "total_tokens": token},
    }


def _corpo(httpx2_mock, indice: int = -1) -> dict[str, Any]:
    return json.loads(httpx2_mock.get_requests()[indice].content)


async def test_conversa_manda_tool_parametri_della_spec_e_messaggi_con_ruoli(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento())
    messaggi = [
        MessaggioChat("sistema", "Sei un assistente"),
        MessaggioChat("utente", "Cosa mi sta finendo?"),
        MessaggioChat(
            "assistente", "", chiamate_tool=(ChiamataTool("c1", "magazzino", '{"testo": ""}'),)
        ),
        MessaggioChat("tool", '{"righe": []}', tool_call_id="c1", nome_tool="magazzino"),
    ]

    await ProviderMistral("chiave-finta").conversa(messaggi, [TOOL])

    corpo = _corpo(httpx2_mock)
    assert corpo["model"] == MODELLO_MISTRAL
    assert corpo["temperature"] == 0
    assert corpo["reasoning_effort"] == "none"
    assert corpo["tool_choice"] == "auto"
    assert corpo["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "magazzino",
                "description": "Stato del magazzino",
                "parameters": {"type": "object", "properties": {"testo": {"type": "string"}}},
            },
        }
    ]
    assert [m["role"] for m in corpo["messages"]] == ["system", "user", "assistant", "tool"]
    assistente, tool = corpo["messages"][2:]
    assert assistente["tool_calls"][0]["id"] == "c1"
    assert assistente["tool_calls"][0]["function"] == {
        "name": "magazzino",
        "arguments": '{"testo": ""}',
    }
    assert tool["tool_call_id"] == "c1"
    assert tool["name"] == "magazzino"
    assert tool["content"] == '{"righe": []}'
    assert "response_format" not in corpo


async def test_conversa_senza_tool_non_li_offre(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_completamento("Risposta"))

    risposta = await ProviderMistral("chiave-finta").conversa([MessaggioChat("utente", "ciao")], [])

    corpo = _corpo(httpx2_mock)
    assert "tools" not in corpo and "tool_choice" not in corpo
    assert risposta.testo == "Risposta"
    assert risposta.chiamate_tool == ()
    assert risposta.motivo_arresto is MotivoArresto.COMPLETA
    assert (risposta.token_ingresso, risposta.token_uscita) == (900, 40)


async def test_conversa_restituisce_le_tool_call_con_argomenti_grezzi(httpx2_mock) -> None:
    httpx2_mock.add_response(
        json=_completamento(
            None,
            tool_calls=[
                {
                    "id": "abc",
                    "type": "function",
                    "function": {"name": "magazzino", "arguments": '{"testo": "latte"}'},
                },
                {
                    "id": "def",
                    "type": "function",
                    "function": {"name": "offerte_valide", "arguments": {"catena": "lidl"}},
                },
            ],
            finish="tool_calls",
        )
    )

    risposta = await ProviderMistral("chiave-finta").conversa(
        [MessaggioChat("utente", "x")], [TOOL]
    )

    assert risposta.testo == ""
    assert risposta.motivo_arresto is MotivoArresto.CHIAMATA_TOOL
    assert risposta.chiamate_tool == (
        ChiamataTool("abc", "magazzino", '{"testo": "latte"}'),
        ChiamataTool("def", "offerte_valide", '{"catena": "lidl"}'),
    )


async def test_conversa_retry_su_429_affidato_all_sdk(httpx2_mock) -> None:
    httpx2_mock.add_response(
        status_code=429, headers={"retry-after-ms": "1"}, json={"message": "troppe"}
    )
    httpx2_mock.add_response(json=_completamento("ok"))

    risposta = await ProviderMistral("chiave-finta").conversa([MessaggioChat("utente", "x")], [])

    assert risposta.testo == "ok"


async def test_incorpora_un_blocco_in_ordine_con_i_token(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_embedding(3, token=12))

    esito = await ProviderMistral("chiave-finta").incorpora(["a", "b", "c"])

    corpo = _corpo(httpx2_mock)
    assert corpo["model"] == MODELLO_EMBEDDING == "mistral-embed-2312"
    assert corpo["input"] == ["a", "b", "c"]
    assert [v[0] for v in esito.vettori] == [0.0, 1.0, 2.0]
    assert esito.token == 12
    assert esito.modello == "mistral-embed-2312"


async def test_incorpora_a_blocchi_somma_i_token(httpx2_mock) -> None:
    testi = [f"t{i}" for i in range(BLOCCO_EMBEDDING + 2)]
    httpx2_mock.add_response(json=_embedding(BLOCCO_EMBEDDING, token=100))
    httpx2_mock.add_response(json=_embedding(2, inizio=BLOCCO_EMBEDDING, token=3))

    esito = await ProviderMistral("chiave-finta").incorpora(testi)

    assert len(httpx2_mock.get_requests()) == 2
    assert _corpo(httpx2_mock, 0)["input"] == testi[:BLOCCO_EMBEDDING]
    assert _corpo(httpx2_mock, 1)["input"] == testi[BLOCCO_EMBEDDING:]
    assert [v[0] for v in esito.vettori] == [float(i) for i in range(len(testi))]
    assert esito.token == 103


async def test_incorpora_risposta_incompleta_solleva(httpx2_mock) -> None:
    httpx2_mock.add_response(json=_embedding(1))

    with pytest.raises(ValueError):
        await ProviderMistral("chiave-finta").incorpora(["a", "b"])


def test_listino_embedding_solo_ingresso() -> None:
    # 0,10 $/Mtok in ingresso (pagina prezzi di Mistral, 7/12/2026).
    assert costo_usd("mistral-embed-2312", 1_000_000, 0) == Decimal("0.10")
    assert costo_usd("mistral-embed", 1_000_000, 0) == Decimal("0.10")


async def test_provider_chat_finto_in_ordine_e_registra() -> None:
    finto = ProviderChatFinto(
        [risposta_tool(("magazzino", {"testo": "latte"})), risposta_testo("fatto")]
    )

    prima = await finto.conversa([MessaggioChat("utente", "x")], [TOOL])
    seconda = await finto.conversa([MessaggioChat("utente", "y")], [])

    assert prima.chiamate_tool[0].argomenti == '{"testo": "latte"}'
    assert prima.motivo_arresto is MotivoArresto.CHIAMATA_TOOL
    assert seconda.testo == "fatto"
    assert [c.tools for c in finto.chiamate] == [(TOOL,), ()]


async def test_incorporatore_finto_deterministico_e_vicino_sulle_parole_comuni() -> None:
    finto = IncorporatoreFinto()

    esito = await finto.incorpora(["tonno all'olio", "tonno al naturale", "biscotti"])

    tonno_a, tonno_b, biscotti = esito.vettori
    assert len(tonno_a) == 1024
    assert esito.vettori[0] == vettore_finto("tonno all'olio")

    def coseno(a: tuple[float, ...], b: tuple[float, ...]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert coseno(tonno_a, tonno_b) > coseno(tonno_a, biscotti)
