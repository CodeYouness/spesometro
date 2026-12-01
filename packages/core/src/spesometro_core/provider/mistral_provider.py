"""`Provider` su Mistral Small 4 (SPEC §3.1, ADR 0002, 0012, 0017). SDK ufficiale su `httpx2`.

Stessi prompt e stessa versione del prompt di Anthropic. Parametri decisi dalla spec: modello
pinnato, `response_format` `json_schema` strict, `temperature` 0, timeout di 60 s. Retry su 429 e
rete affidato all'SDK, ma l'SDK Mistral non conta i tentativi: ha un tempo massimo (ADR 0017).
Cambiando uno di questi valori va cambiata anche `VERSIONE_PROMPT`.
"""

import base64
from collections.abc import Mapping, Sequence
from typing import Any

from mistralai.client import Mistral
from mistralai.client.utils import BackoffStrategy, RetryConfig

from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno
from spesometro_core.provider.comune import messaggi, traccia_provider
from spesometro_core.provider.schema import adatta_schema

MODELLO_MISTRAL = "mistral-small-2603"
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
