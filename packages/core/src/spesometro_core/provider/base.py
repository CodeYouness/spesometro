"""Interfaccia del `Provider` di visione (ADR 0012). Nulla di specifico degli scontrini.

Il ticket sui volantini lo riusa così com'è: cambiano solo prompt e schema. Il modulo non
importa nessun SDK.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, Protocol


class MotivoArresto(StrEnum):
    """Perché il modello ha smesso di scrivere, uguale per tutti i provider."""

    COMPLETA = "completa"  # fine naturale: il JSON dovrebbe essere intero
    TRONCATA = "troncata"  # limite di token raggiunto: il JSON può essere tagliato
    RIFIUTO = "rifiuto"  # il modello ha rifiutato: il testo può non essere JSON
    ALTRO = "altro"  # qualunque altro motivo, anche sconosciuto
    CHIAMATA_TOOL = "chiamata_tool"  # solo `conversa`: il modello ha chiesto delle tool call


@dataclass(frozen=True)
class Turno:
    """Un turno di conversazione dopo la richiesta iniziale (immagini + prompt)."""

    ruolo: Literal["assistant", "user"]
    testo: str


@dataclass(frozen=True)
class RispostaProvider:
    testo_json: str  # il JSON come l'ha scritto il modello, non ancora interpretato
    modello: str  # identificativo restituito dal servizio
    token_ingresso: int
    token_uscita: int
    motivo_arresto: MotivoArresto


class Provider(Protocol):
    modello: str  # il modello pinnato: nome della cartella delle predizioni se la chiamata fallisce

    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        """Una chiamata al modello.

        `immagini`: JPEG, nell'ordine in cui vanno mostrate. `schema`: JSON Schema intero del
        risultato; ogni implementazione lo adatta ai limiti del proprio servizio, la validazione
        vera resta quella Pydantic di chi chiama. `turni_precedenti`: la conversazione che segue
        la richiesta iniziale (di norma `assistant` con la risposta precedente, poi `user` con
        la correzione); l'ultimo turno è sempre dell'utente. Errori del servizio (rate limit,
        rete, autenticazione) non vengono trasformati: salgono come eccezioni dell'SDK.
        """
        ...
