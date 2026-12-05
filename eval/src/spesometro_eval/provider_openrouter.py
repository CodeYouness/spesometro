"""`Provider` su OpenRouter, **solo per l'eval** (confronto con modelli di altri fornitori, 5/12).

Un solo provider apre Gemini, GPT, Qwen e DeepSeek con la stessa chiave (`OPENROUTER_API_KEY`).
Non è tra i provider scelti da `VISION_PROVIDER`/`TEXT_PROVIDER`: l'app non lo usa. Portare in
produzione un modello di qui richiede un ADR e la dichiarazione del trasferimento in `/privacy`.

API compatibile con OpenAI (`/chat/completions`) chiamata con `httpx2`, lo stesso client degli
SDK Anthropic e Mistral. Parametri come il provider Mistral: `response_format` `json_schema`
strict, `temperature` 0, timeout di 60 s. Privacy (SPEC §3.2): `provider.data_collection`
`deny` e `zdr` sempre accesi; i fornitori che non li rispettano sono esclusi da OpenRouter.

Il nome del modello per listino e cartelle è l'id OpenRouter con `/` → `--`
(`google/gemini-x` → `google--gemini-x`): una cartella per modello, mai sottocartelle.
"""

import asyncio
import base64
from collections.abc import Mapping, Sequence
from typing import Any

import httpx2
from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno
from spesometro_core.provider.comune import messaggi, traccia_provider
from spesometro_core.provider.schema import adatta_schema

URL_OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
TEMPERATURA = 0
TIMEOUT_S = 60.0
MAX_TOKEN = 16000
TENTATIVI = 3  # 429, 5xx e rete: 3 tentativi con attesa di 1 s e 2 s
PREFERENZE_PRIVACY = {"data_collection": "deny", "zdr": True}

_MOTIVI_ARRESTO = {
    "stop": MotivoArresto.COMPLETA,
    "length": MotivoArresto.TRONCATA,
    "content_filter": MotivoArresto.RIFIUTO,
}


def nome_modello(id_openrouter: str) -> str:
    """L'id OpenRouter come nome di cartella e voce di listino."""
    return id_openrouter.replace("/", "--")


def id_openrouter(nome: str) -> str:
    return nome.replace("--", "/")


class ErroreOpenRouter(RuntimeError):
    """Risposta di errore di OpenRouter dopo i tentativi; il messaggio non contiene la chiave."""


class ProviderOpenRouter:
    def __init__(self, api_key: str, modello: str) -> None:
        """`modello`: id OpenRouter (`google/gemini-x`) o nome con `--`."""
        self.modello = nome_modello(id_openrouter(modello))
        self._id = id_openrouter(self.modello)
        self._intestazioni = {"Authorization": f"Bearer {api_key}"}

    @traccia_provider("openrouter")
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
                "image_url": {
                    "url": "data:image/jpeg;base64,"
                    + base64.standard_b64encode(jpeg).decode("ascii")
                },
            }
            for jpeg in immagini
        ]
        corpo = {
            "model": self._id,
            "messages": messaggi(contenuto, turni_precedenti),
            "temperature": TEMPERATURA,
            "max_tokens": MAX_TOKEN,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "risposta",
                    "schema": adatta_schema(schema),
                    "strict": True,
                },
            },
            "provider": {**PREFERENZE_PRIVACY, "require_parameters": True},
        }
        dati = await self._chiama(corpo)
        scelta = dati["choices"][0]
        uso = dati.get("usage") or {}
        return RispostaProvider(
            testo_json=scelta["message"].get("content") or "",
            modello=self.modello,
            token_ingresso=int(uso.get("prompt_tokens", 0)),
            token_uscita=int(uso.get("completion_tokens", 0)),
            motivo_arresto=_MOTIVI_ARRESTO.get(
                str(scelta.get("finish_reason")), MotivoArresto.ALTRO
            ),
        )

    async def _chiama(self, corpo: Mapping[str, Any]) -> dict[str, Any]:
        async with httpx2.AsyncClient(timeout=TIMEOUT_S) as client:
            for tentativo in range(TENTATIVI):
                ultimo = tentativo == TENTATIVI - 1
                try:
                    risposta = await client.post(
                        URL_OPENROUTER, json=corpo, headers=self._intestazioni
                    )
                except httpx2.TransportError:
                    if ultimo:
                        raise
                else:
                    if risposta.status_code == 200:
                        dati = risposta.json()
                        if "error" not in dati:
                            return dati
                        if ultimo:
                            raise ErroreOpenRouter(f"{self._id}: {dati['error']}")
                    elif risposta.status_code != 429 and risposta.status_code < 500 or ultimo:
                        raise ErroreOpenRouter(
                            f"{self._id}: HTTP {risposta.status_code}: {risposta.text[:300]}"
                        )
                await asyncio.sleep(2**tentativo)
        raise AssertionError("irraggiungibile")


URL_MODELLI = "https://openrouter.ai/api/v1/models"


def registra_prezzo(id_modello: str) -> None:
    """Mette nel listino il prezzo del modello letto da OpenRouter (elenco pubblico, senza
    chiave). Solo eval: il listino dell'app resta quello scritto a mano in `core`."""
    from decimal import Decimal

    from spesometro_core.provider.listino import LISTINO, PrezzoModello

    elenco = httpx2.get(URL_MODELLI, timeout=TIMEOUT_S).raise_for_status().json()["data"]
    voce = next((m for m in elenco if m["id"] == id_openrouter(id_modello)), None)
    if voce is None:
        raise ErroreOpenRouter(f"{id_modello}: modello non trovato su OpenRouter")
    milione = Decimal(1_000_000)
    LISTINO[nome_modello(voce["id"])] = PrezzoModello(
        ingresso_per_mtok=Decimal(voce["pricing"]["prompt"]) * milione,
        uscita_per_mtok=Decimal(voce["pricing"]["completion"]) * milione,
    )
