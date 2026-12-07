"""Tool calling ed embedding: tipi propri, nessun tipo dell'SDK (ADR 0012, ADR 0031).

Accanto a `Provider.genera` (risposta JSON a schema), due operazioni per la chat:
`ProviderChat.conversa` (una chiamata con messaggi e definizioni dei tool: il modello risponde
con un testo o chiede delle tool call) e `Incorporatore.incorpora` (embedding di testi). Oggi le
implementa solo `ProviderMistral` (più i finti dei test): Anthropic sarebbe un'altra
implementazione degli stessi protocolli. Il modulo non importa nessun SDK.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from spesometro_core.provider.base import MotivoArresto

type RuoloMessaggio = Literal["sistema", "utente", "assistente", "tool"]


@dataclass(frozen=True, slots=True)
class ChiamataTool:
    """Una tool call chiesta dal modello: `argomenti` è il JSON grezzo, ancora da validare."""

    id: str
    nome: str
    argomenti: str


@dataclass(frozen=True, slots=True)
class MessaggioChat:
    """Un messaggio della conversazione mandata al modello.

    `assistente` può portare le `chiamate_tool` che ha chiesto; `tool` porta il risultato di una
    di esse (`tool_call_id` e `nome_tool` la identificano).
    """

    ruolo: RuoloMessaggio
    testo: str
    chiamate_tool: tuple[ChiamataTool, ...] = ()
    tool_call_id: str | None = None
    nome_tool: str | None = None


@dataclass(frozen=True, slots=True)
class DefinizioneTool:
    """Un tool offerto al modello: nome, descrizione e JSON Schema degli argomenti."""

    nome: str
    descrizione: str
    parametri: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RispostaChat:
    testo: str
    chiamate_tool: tuple[ChiamataTool, ...]
    modello: str
    token_ingresso: int
    token_uscita: int
    motivo_arresto: MotivoArresto


class ProviderChat(Protocol):
    modello: str

    async def conversa(
        self, messaggi: Sequence[MessaggioChat], tools: Sequence[DefinizioneTool]
    ) -> RispostaChat:
        """Una chiamata al modello. Con `tools` vuoto il modello deve rispondere col testo.
        Errori del servizio (rete, 429 dopo i retry, autenticazione) salgono come eccezioni."""
        ...


@dataclass(frozen=True, slots=True)
class Incorporamento:
    """Un vettore per testo, nello stesso ordine; `token` è il totale dei token di ingresso."""

    vettori: tuple[tuple[float, ...], ...]
    modello: str
    token: int


class Incorporatore(Protocol):
    modello_embedding: str

    async def incorpora(self, testi: Sequence[str]) -> Incorporamento:
        """Embedding di `testi`, mandati al servizio a blocchi di `BLOCCO_EMBEDDING`; i token
        sono la somma dei blocchi. Errori del servizio salgono come eccezioni."""
        ...


# Testi per richiesta di embedding: oltre, `incorpora` divide in più richieste.
BLOCCO_EMBEDDING = 64
