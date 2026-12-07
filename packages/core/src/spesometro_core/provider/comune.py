"""Pezzi condivisi dai provider reali: tracce senza dati e conversione dei turni in messaggi.

Le differenze tra gli SDK (formato delle immagini, parametri) restano in ciascun provider.
"""

from collections.abc import Callable, Sequence
from typing import Any, Literal

from langsmith import traceable

from spesometro_core.provider.base import Turno


def _senza_dati(_: dict[str, Any]) -> dict[str, Any]:
    # Le tracce non portano mai immagini né JSON, anche se LANGSMITH_HIDE_* fosse dimenticata.
    return {}


def traccia_provider(
    nome: str, run_type: Literal["llm", "embedding"] = "llm"
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decoratore delle chiamate ai provider (`genera`, `conversa`, `incorpora`): una traccia
    `provider.<nome>` con ingressi e uscite vuoti."""
    return traceable(
        run_type=run_type,
        name=f"provider.{nome}",
        process_inputs=_senza_dati,
        process_outputs=_senza_dati,
    )


def messaggi(contenuto: list[dict[str, Any]], turni: Sequence[Turno]) -> list[dict[str, Any]]:
    """Il primo messaggio dell'utente (`contenuto`) seguito dai turni della conversazione."""
    elenco: list[dict[str, Any]] = [{"role": "user", "content": contenuto}]
    return elenco + [{"role": turno.ruolo, "content": turno.testo} for turno in turni]
