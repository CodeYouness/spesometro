"""`Provider` su Mistral Small 4 (SPEC §3.1, ADR 0002, 0012, 0017). SDK ufficiale su `httpx2`.

Stessi prompt e stessa versione del prompt di Anthropic. Parametri decisi dalla spec: modello
pinnato, `response_format` `json_schema` strict, `temperature` 0, timeout di 60 s. Retry su 429 e
rete affidato all'SDK, ma l'SDK Mistral non conta i tentativi: ha un tempo massimo (ADR 0017).
Cambiando uno di questi valori va cambiata anche `VERSIONE_PROMPT`.
"""

import base64
import json
from collections.abc import Mapping, Sequence
from typing import Any

from mistralai.client import Mistral
from mistralai.client.utils import BackoffStrategy, RetryConfig

from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno
from spesometro_core.provider.chat import (
    BLOCCO_EMBEDDING,
    ChiamataTool,
    DefinizioneTool,
    Incorporamento,
    MessaggioChat,
    RispostaChat,
)
from spesometro_core.provider.comune import messaggi, traccia_provider
from spesometro_core.provider.schema import adatta_schema

MODELLO_MISTRAL = "mistral-small-2603"
# Embedding della chat (ADR 0031): 1024 dimensioni, stesso fornitore e stessa chiave.
MODELLO_EMBEDDING = "mistral-embed-2312"
# Chat senza ragionamento (SPEC §3.6): risposte brevi su dati già calcolati dai tool.
REASONING_EFFORT_CHAT = "none"
TEMPERATURA = 0
TIMEOUT_MS = 60_000  # per tentativo
# "2 retry con backoff" approssimati: attese di 0,5 s e 1 s (senza jitter), poi basta se il terzo
# tentativo è fallito dopo più di 1,4 s dal primo. Con errori lenti (timeout) i retry sono meno.
CONFIG_RETRY = RetryConfig(
    "backoff",
    BackoffStrategy(
        initial_interval=500, max_interval=8_000, exponent=2.0, max_elapsed_time=1_400, jitter_ms=0
    ),
    retry_connection_errors=True,
)

# Mistral non ha un motivo `refusal`: un rifiuto arriva come `stop` con testo non valido.
_MOTIVI_ARRESTO = {
    "stop": MotivoArresto.COMPLETA,
    "length": MotivoArresto.TRONCATA,
    "model_length": MotivoArresto.TRONCATA,
}


def _testo(contenuto: Any) -> str:
    if contenuto is None:
        return ""
    if isinstance(contenuto, str):
        return contenuto
    return "".join(getattr(blocco, "text", "") or "" for blocco in contenuto)


class ProviderMistral:
    modello = MODELLO_MISTRAL

    def __init__(self, api_key: str | None = None) -> None:
        self.client = Mistral(api_key=api_key, retry_config=CONFIG_RETRY, timeout_ms=TIMEOUT_MS)

    @traccia_provider("mistral")
    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        contenuto: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        contenuto += [
            {
                "type": "image_url",
                "image_url": "data:image/jpeg;base64,"
                + base64.standard_b64encode(jpeg).decode("ascii"),
            }
            for jpeg in immagini
        ]

        risposta = await self.client.chat.complete_async(
            model=MODELLO_MISTRAL,
            messages=messaggi(contenuto, turni_precedenti),
            temperature=TEMPERATURA,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "scontrino",
                    "schema": adatta_schema(schema),
                    "strict": True,
                },
            },
        )
        scelta = risposta.choices[0]
        return RispostaProvider(
            testo_json=_testo(scelta.message.content),
            modello=risposta.model,
            token_ingresso=risposta.usage.prompt_tokens,
            token_uscita=risposta.usage.completion_tokens,
            motivo_arresto=_MOTIVI_ARRESTO.get(str(scelta.finish_reason), MotivoArresto.ALTRO),
        )

    # --- Chat con tool calling ed embedding (ADR 0031) ---------------------------------------

    @traccia_provider("mistral.chat")
    async def conversa(
        self, messaggi: Sequence[MessaggioChat], tools: Sequence[DefinizioneTool]
    ) -> RispostaChat:
        """Una chiamata di chat (SPEC §3.6): `reasoning_effort="none"`, `temperature` 0, stessi
        timeout e retry di `genera` (ADR 0017). Con `tools` il modello sceglie (`auto`); senza,
        nessun tool è offerto e deve rispondere col testo."""
        argomenti: dict[str, Any] = {}
        if tools:
            argomenti = {
                "tools": [_tool_mistral(t) for t in tools],
                "tool_choice": "auto",
            }
        risposta = await self.client.chat.complete_async(
            model=MODELLO_MISTRAL,
            messages=[_messaggio_mistral(m) for m in messaggi],
            temperature=TEMPERATURA,
            reasoning_effort=REASONING_EFFORT_CHAT,
            **argomenti,
        )
        scelta = risposta.choices[0]
        chiamate = tuple(
            ChiamataTool(
                id=c.id or f"chiamata-{i}",
                nome=c.function.name,
                argomenti=_argomenti_json(c.function.arguments),
            )
            for i, c in enumerate(scelta.message.tool_calls or [])
        )
        motivo = str(scelta.finish_reason)
        return RispostaChat(
            testo=_testo(scelta.message.content),
            chiamate_tool=chiamate,
            modello=risposta.model,
            token_ingresso=risposta.usage.prompt_tokens or 0,
            token_uscita=risposta.usage.completion_tokens or 0,
            motivo_arresto=MotivoArresto.CHIAMATA_TOOL
            if motivo == "tool_calls"
            else _MOTIVI_ARRESTO.get(motivo, MotivoArresto.ALTRO),
        )

    modello_embedding = MODELLO_EMBEDDING

    @traccia_provider("mistral.embedding", run_type="embedding")
    async def incorpora(self, testi: Sequence[str]) -> Incorporamento:
        """Embedding `mistral-embed-2312` (1024 dimensioni) a blocchi di `BLOCCO_EMBEDDING`."""
        vettori: list[tuple[float, ...]] = []
        token = 0
        modello = MODELLO_EMBEDDING
        for inizio in range(0, len(testi), BLOCCO_EMBEDDING):
            blocco = list(testi[inizio : inizio + BLOCCO_EMBEDDING])
            risposta = await self.client.embeddings.create_async(
                model=MODELLO_EMBEDDING, inputs=blocco
            )
            dati = sorted(risposta.data, key=lambda d: d.index or 0)
            if len(dati) != len(blocco) or any(d.embedding is None for d in dati):
                raise ValueError("risposta di embedding incompleta")
            vettori += [tuple(d.embedding or ()) for d in dati]
            token += risposta.usage.prompt_tokens or 0
            modello = risposta.model
        return Incorporamento(vettori=tuple(vettori), modello=modello, token=token)


def _tool_mistral(tool: DefinizioneTool) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.nome,
            "description": tool.descrizione,
            "parameters": dict(tool.parametri),
        },
    }


_RUOLI_MISTRAL = {"sistema": "system", "utente": "user", "assistente": "assistant", "tool": "tool"}


def _messaggio_mistral(messaggio: MessaggioChat) -> dict[str, Any]:
    ruolo = _RUOLI_MISTRAL[messaggio.ruolo]
    if messaggio.ruolo == "tool":
        return {
            "role": ruolo,
            "content": messaggio.testo,
            "tool_call_id": messaggio.tool_call_id,
            "name": messaggio.nome_tool,
        }
    if messaggio.ruolo == "assistente" and messaggio.chiamate_tool:
        return {
            "role": ruolo,
            "content": messaggio.testo,
            "tool_calls": [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.nome, "arguments": c.argomenti},
                }
                for c in messaggio.chiamate_tool
            ],
        }
    return {"role": ruolo, "content": messaggio.testo}


def _argomenti_json(argomenti: Any) -> str:
    """L'SDK dà gli argomenti come stringa JSON o come dizionario: sempre una stringa."""
    if isinstance(argomenti, str):
        return argomenti
    return json.dumps(argomenti, ensure_ascii=False)
