"""`ProviderFinto`: risposte programmate, per i test (core ed eval). Nessuna rete, nessun SDK."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno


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
