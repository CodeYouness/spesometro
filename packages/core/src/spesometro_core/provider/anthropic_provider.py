"""`Provider` su Claude Haiku 5.5 (SPEC §3.2, ADR 0012). SDK ufficiale su `httpx2`.

Parametri decisi dalla spec: modello pinnato, structured output con `output_config.format`,
`effort` esplicito, `max_tokens` 16000, nessun parametro di campionamento, thinking adattivo al
default. Retry su 429 e rete affidato all'SDK (2 retry con backoff), timeout per tentativo:
nessun ciclo di retry scritto a mano. Cambiando uno di questi valori va cambiata anche
`VERSIONE_PROMPT` (è l'etichetta delle estrazioni).
"""

import base64
import json
from collections.abc import Mapping, Sequence
from typing import Any

from anthropic import AsyncAnthropic

from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno
from spesometro_core.provider.chat import (
    ChiamataTool,
    DefinizioneTool,
    MessaggioChat,
    RispostaChat,
)
from spesometro_core.provider.comune import messaggi, traccia_provider
from spesometro_core.provider.schema import adatta_schema

MODELLO_ANTHROPIC = "claude-haiku-5-5"
EFFORT = "medium"
MAX_TOKEN = 16000
MAX_RETRY = 2
TIMEOUT_S = 60.0  # per tentativo
# Chat (CHAT_PROVIDER=anthropic, precisazione dell'ADR 0031): risposte brevi su dati già
# calcolati dai tool, come Mistral con `reasoning_effort="none"`. Thinking spento (Haiku 5.5 lo
# accetta fino a effort `high`): i messaggi della chat non conservano i blocchi `thinking` tra un
# giro di tool e l'altro. Nessun parametro di campionamento (Haiku 5.5 rifiuta valori diversi
# dal default).
EFFORT_CHAT = "low"
MAX_TOKEN_CHAT = 4000

_MOTIVI_ARRESTO = {
    "end_turn": MotivoArresto.COMPLETA,
    "stop_sequence": MotivoArresto.COMPLETA,
    "max_tokens": MotivoArresto.TRONCATA,
    "model_context_window_exceeded": MotivoArresto.TRONCATA,
    "refusal": MotivoArresto.RIFIUTO,
    "tool_use": MotivoArresto.CHIAMATA_TOOL,
}


class ProviderAnthropic:
    modello = MODELLO_ANTHROPIC

    def __init__(
        self,
        api_key: str | None = None,
        modello: str = MODELLO_ANTHROPIC,
        effort: str = EFFORT,
        *,
        timeout_s: float = TIMEOUT_S,
        max_retry: int = MAX_RETRY,
    ) -> None:
        # `modello` ed `effort` diversi dal default servono solo all'eval (confronti):
        # l'app costruisce sempre il provider col modello pinnato.
        # `timeout_s` e `max_retry` li cambia solo il matching (`crea_provider_testo`).
        self.modello = modello
        self.effort = effort
        self.client = AsyncAnthropic(api_key=api_key, timeout=timeout_s, max_retries=max_retry)

    @traccia_provider("anthropic")
    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        contenuto: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.standard_b64encode(jpeg).decode("ascii"),
                },
            }
            for jpeg in immagini
        ]
        contenuto.append({"type": "text", "text": prompt})

        risposta = await self.client.messages.create(
            model=self.modello,
            max_tokens=MAX_TOKEN,
            messages=messaggi(contenuto, turni_precedenti),
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": adatta_schema(schema)},
            },
        )
        # I blocchi `thinking` vengono prima del testo: il JSON è nei blocchi di testo.
        testo = "".join(blocco.text for blocco in risposta.content if blocco.type == "text")
        return RispostaProvider(
            testo_json=testo,
            modello=risposta.model,
            token_ingresso=risposta.usage.input_tokens,
            token_uscita=risposta.usage.output_tokens,
            motivo_arresto=_MOTIVI_ARRESTO.get(risposta.stop_reason or "", MotivoArresto.ALTRO),
        )

    # --- Chat con tool calling (precisazione dell'ADR 0031) -----------------------------------

    @traccia_provider("anthropic.chat")
    async def conversa(
        self, messaggi: Sequence[MessaggioChat], tools: Sequence[DefinizioneTool]
    ) -> RispostaChat:
        """Una chiamata di chat con lo stesso contratto di `ProviderMistral.conversa`: con
        `tools` il modello sceglie (`auto`); senza, nessun tool offerto. Retry e timeout
        dell'SDK come `genera`."""
        sistema, conversazione = messaggi_anthropic(messaggi)
        argomenti: dict[str, Any] = {}
        if sistema:
            argomenti["system"] = sistema
        if tools:
            argomenti["tools"] = [_tool_anthropic(t) for t in tools]
            argomenti["tool_choice"] = {"type": "auto"}
        risposta = await self.client.messages.create(
            model=self.modello,
            max_tokens=MAX_TOKEN_CHAT,
            messages=conversazione,
            thinking={"type": "disabled"},
            output_config={"effort": EFFORT_CHAT},
            **argomenti,
        )
        testo = "".join(b.text for b in risposta.content if b.type == "text")
        chiamate = tuple(
            ChiamataTool(id=b.id, nome=b.name, argomenti=json.dumps(b.input, ensure_ascii=False))
            for b in risposta.content
            if b.type == "tool_use"
        )
        return RispostaChat(
            testo=testo,
            chiamate_tool=chiamate,
            modello=risposta.model,
            token_ingresso=risposta.usage.input_tokens,
            token_uscita=risposta.usage.output_tokens,
            motivo_arresto=_MOTIVI_ARRESTO.get(risposta.stop_reason or "", MotivoArresto.ALTRO),
        )


def _tool_anthropic(tool: DefinizioneTool) -> dict[str, Any]:
    schema = dict(tool.parametri) or {"type": "object", "properties": {}}
    return {"name": tool.nome, "description": tool.descrizione, "input_schema": schema}


def _input_tool(argomenti: str) -> dict[str, Any]:
    """Gli argomenti salvati sono JSON grezzo del modello: se non sono un oggetto valido, il
    blocco `tool_use` riparte vuoto (il risultato del tool ha già detto che non erano validi)."""
    try:
        valore = json.loads(argomenti) if argomenti else {}
    except ValueError:
        return {}
    return valore if isinstance(valore, dict) else {}


def messaggi_anthropic(
    messaggi: Sequence[MessaggioChat],
) -> tuple[str, list[dict[str, Any]]]:
    """I messaggi della chat nel formato Messages: i `sistema` vanno nel parametro `system`, le
    tool call dell'assistente in blocchi `tool_use`, i risultati dei tool in blocchi
    `tool_result` di un messaggio `user` (risultati consecutivi nello stesso messaggio)."""
    sistema: list[str] = []
    uscita: list[dict[str, Any]] = []
    for m in messaggi:
        if m.ruolo == "sistema":
            sistema.append(m.testo)
        elif m.ruolo == "utente":
            uscita.append({"role": "user", "content": m.testo})
        elif m.ruolo == "assistente":
            blocchi: list[dict[str, Any]] = []
            if m.testo:
                blocchi.append({"type": "text", "text": m.testo})
            blocchi += [
                {"type": "tool_use", "id": c.id, "name": c.nome, "input": _input_tool(c.argomenti)}
                for c in m.chiamate_tool
            ]
            uscita.append({"role": "assistant", "content": blocchi or m.testo})
        else:
            risultato = {
                "type": "tool_result",
                "tool_use_id": m.tool_call_id,
                "content": m.testo,
            }
            precedente = uscita[-1] if uscita else None
            if (
                precedente is not None
                and precedente["role"] == "user"
                and isinstance(precedente["content"], list)
                and all(b.get("type") == "tool_result" for b in precedente["content"])
            ):
                precedente["content"].append(risultato)
            else:
                uscita.append({"role": "user", "content": [risultato]})
    return "\n\n".join(sistema), uscita
