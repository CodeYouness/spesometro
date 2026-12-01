"""Scelta del provider da `VISION_PROVIDER` e dalla chiave corrispondente (SPEC §3.2).

Pensata per l'avvio dell'app e dell'eval: un valore sconosciuto o una chiave mancante danno
errore subito, non alla prima foto. Per aggiungere un provider (`mistral`, ticket 05) basta una
voce in `_FABBRICHE`.
"""

import os
from collections.abc import Callable, Mapping

from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.base import Provider
from spesometro_core.provider.mistral_provider import ProviderMistral

VARIABILE_PROVIDER = "VISION_PROVIDER"
PROVIDER_PREDEFINITO = "anthropic"


class ErroreConfigurazioneProvider(ValueError):
    """Configurazione del provider non valida. Il messaggio nomina la variabile, mai il valore
    di una chiave."""


# Nome del provider -> (variabile con la chiave, come costruirlo dalla chiave).
_FABBRICHE: dict[str, tuple[str, Callable[[str], Provider]]] = {
    "anthropic": ("ANTHROPIC_API_KEY", ProviderAnthropic),
    "mistral": ("MISTRAL_API_KEY", ProviderMistral),
}


def crea_provider(env: Mapping[str, str] | None = None) -> Provider:
    env = os.environ if env is None else env
    nome = env.get(VARIABILE_PROVIDER) or PROVIDER_PREDEFINITO
    if nome not in _FABBRICHE:
        ammessi = ", ".join(sorted(_FABBRICHE))
        raise ErroreConfigurazioneProvider(
            f"{VARIABILE_PROVIDER}={nome!r} non è un provider noto (ammessi: {ammessi})"
        )
    variabile_chiave, costruisci = _FABBRICHE[nome]
    chiave = env.get(variabile_chiave, "").strip()
    if not chiave:
        raise ErroreConfigurazioneProvider(
            f"{variabile_chiave} mancante: serve per {VARIABILE_PROVIDER}={nome}"
        )
    return costruisci(chiave)
