"""`Provider` su Claude Haiku 5.5 (SPEC §3.2, ADR 0012). SDK ufficiale su `httpx2`.

Parametri decisi dalla spec: modello pinnato, structured output con `output_config.format`,
`effort` esplicito, `max_tokens` 16000, nessun parametro di campionamento, thinking adattivo al
default. Retry su 429 e rete affidato all'SDK (2 retry con backoff), timeout per tentativo:
nessun ciclo di retry scritto a mano. Cambiando uno di questi valori va cambiata anche
`VERSIONE_PROMPT` (è l'etichetta delle estrazioni).
"""

import base64
from collections.abc import Mapping, Sequence
from typing import Any

from anthropic import AsyncAnthropic
from langsmith import traceable

from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno
from spesometro_core.provider.schema import adatta_schema

MODELLO_ANTHROPIC = "claude-haiku-5-5"
EFFORT = "medium"
MAX_TOKEN = 16000
MAX_RETRY = 2
TIMEOUT_S = 60.0  # per tentativo

_MOTIVI_ARRESTO = {
    "end_turn": MotivoArresto.COMPLETA,
    "stop_sequence": MotivoArresto.COMPLETA,
    "max_tokens": MotivoArresto.TRONCATA,
    "model_context_window_exceeded": MotivoArresto.TRONCATA,
    "refusal": MotivoArresto.RIFIUTO,
}


def _senza_dati(_: dict[str, Any]) -> dict[str, Any]:
    # Le tracce non portano mai immagini né JSON, anche se LANGSMITH_HIDE_* fosse dimenticata.
    return {}


class ProviderAnthropic:
    def __init__(self, api_key: str | None = None) -> None:
        self.client = AsyncAnthropic(api_key=api_key, timeout=TIMEOUT_S, max_retries=MAX_RETRY)

    @traceable(
        run_type="llm",
        name="provider.anthropic",
        process_inputs=_senza_dati,
        process_outputs=_senza_dati,
    )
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
        messaggi: list[dict[str, Any]] = [{"role": "user", "content": contenuto}]
        messaggi += [{"role": turno.ruolo, "content": turno.testo} for turno in turni_precedenti]

        risposta = await self.client.messages.create(
            model=MODELLO_ANTHROPIC,
            max_tokens=MAX_TOKEN,
            messages=messaggi,
            output_config={
                "effort": EFFORT,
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
