"""`ProviderFinto`: risposte programmate, per i test (core ed eval). Nessuna rete, nessun SDK."""

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno
from spesometro_core.provider.chat import (
    ChiamataTool,
    DefinizioneTool,
    Incorporamento,
    MessaggioChat,
    RispostaChat,
)


@dataclass(frozen=True)
class ChiamataProvider:
    immagini: tuple[bytes, ...]
    prompt: str
    schema: Mapping[str, Any]
    turni_precedenti: tuple[Turno, ...]


class ProviderFinto:
    """Restituisce in ordine le risposte programmate (un'eccezione programmata viene sollevata)
    e registra ogni chiamata in `chiamate`."""

    modello = "claude-haiku-5-5"

    def __init__(self, risposte: Sequence[RispostaProvider | Exception]) -> None:
        self._risposte = list(risposte)
        self.chiamate: list[ChiamataProvider] = []

    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        self.chiamate.append(
            ChiamataProvider(tuple(immagini), prompt, schema, tuple(turni_precedenti))
        )
        assert self._risposte, "ProviderFinto: finite le risposte programmate"
        risposta = self._risposte.pop(0)
        if isinstance(risposta, Exception):
            raise risposta
        return risposta


def risposta_finta(
    contenuto: Mapping[str, Any] | str,
    *,
    modello: str = "claude-haiku-5-5",
    token_ingresso: int = 1000,
    token_uscita: int = 500,
    motivo_arresto: MotivoArresto = MotivoArresto.COMPLETA,
) -> RispostaProvider:
    """Un dict viene serializzato in JSON; una stringa passa così com'è (JSON rotto compreso)."""
    testo = contenuto if isinstance(contenuto, str) else json.dumps(contenuto)
    return RispostaProvider(testo, modello, token_ingresso, token_uscita, motivo_arresto)


# --- Chat ed embedding (ADR 0031) -------------------------------------------------------------


@dataclass(frozen=True)
class ChiamataChat:
    messaggi: tuple[MessaggioChat, ...]
    tools: tuple[DefinizioneTool, ...]


class ProviderChatFinto:
    """`conversa` con risposte programmate in ordine (un'eccezione programmata viene sollevata);
    registra ogni chiamata in `chiamate`."""

    modello = "mistral-small-2603"

    def __init__(self, risposte: Sequence[RispostaChat | BaseException]) -> None:
        self._risposte = list(risposte)
        self.chiamate: list[ChiamataChat] = []

    async def conversa(
        self, messaggi: Sequence[MessaggioChat], tools: Sequence[DefinizioneTool]
    ) -> RispostaChat:
        self.chiamate.append(ChiamataChat(tuple(messaggi), tuple(tools)))
        assert self._risposte, "ProviderChatFinto: finite le risposte programmate"
        risposta = self._risposte.pop(0)
        if isinstance(risposta, BaseException):
            raise risposta
        return risposta


def risposta_testo(
    testo: str, *, token_ingresso: int = 1000, token_uscita: int = 100
) -> RispostaChat:
    """Una risposta finale del modello finto, senza tool call."""
    return RispostaChat(
        testo, (), "mistral-small-2603", token_ingresso, token_uscita, MotivoArresto.COMPLETA
    )


def risposta_tool(
    *chiamate: tuple[str, Mapping[str, Any] | str],
    token_ingresso: int = 1000,
    token_uscita: int = 50,
) -> RispostaChat:
    """Una risposta che chiede delle tool call: coppie (nome, argomenti); gli argomenti dict
    diventano JSON, una stringa passa così com'è (JSON rotto compreso)."""
    return RispostaChat(
        "",
        tuple(
            ChiamataTool(
                id=f"chiamata-{i}",
                nome=nome,
                argomenti=argomenti if isinstance(argomenti, str) else json.dumps(argomenti),
            )
            for i, (nome, argomenti) in enumerate(chiamate)
        ),
        "mistral-small-2603",
        token_ingresso,
        token_uscita,
        MotivoArresto.CHIAMATA_TOOL,
    )


def vettore_finto(testo: str, dimensioni: int = 1024) -> tuple[float, ...]:
    """Vettore deterministico di un testo: ogni parola (minuscola, di almeno 3 lettere) accende
    una dimensione scelta dal suo hash, poi la norma è 1. Testi con parole in comune hanno
    distanza coseno minore: basta per i test della ricerca, senza modelli né rete."""
    vettore = [0.0] * dimensioni
    for parola in re.findall(r"\w{3,}", testo.lower()):
        indice = int.from_bytes(hashlib.sha256(parola.encode()).digest()[:4], "big") % dimensioni
        vettore[indice] += 1.0
    norma = math.sqrt(sum(v * v for v in vettore))
    if norma == 0:
        vettore[0] = 1.0
        norma = 1.0
    return tuple(v / norma for v in vettore)


class IncorporatoreFinto:
    """`incorpora` con `vettore_finto`, 1 token a parola; un'eccezione in `errore` viene
    sollevata a ogni chiamata. Registra i testi ricevuti in `chiamate`."""

    modello_embedding = "mistral-embed-2312"

    def __init__(self, *, errore: BaseException | None = None) -> None:
        self.errore = errore
        self.chiamate: list[tuple[str, ...]] = []

    async def incorpora(self, testi: Sequence[str]) -> Incorporamento:
        self.chiamate.append(tuple(testi))
        if self.errore is not None:
            raise self.errore
        return Incorporamento(
            vettori=tuple(vettore_finto(t) for t in testi),
            modello=self.modello_embedding,
            token=sum(len(t.split()) for t in testi),
        )
