"""Scelta del provider da una variabile d'ambiente e dalla chiave corrispondente.

Due usi indipendenti: la visione da `VISION_PROVIDER` (default `anthropic`, SPEC §3.2) e il
modello di testo del matching da `TEXT_PROVIDER` (default `mistral`, SPEC §3.3, ADR 0021).
Pensata per l'avvio dell'app e dell'eval: un valore sconosciuto o una chiave mancante danno
errore subito, non alla prima chiamata. Per aggiungere un provider basta una voce in `_FABBRICHE`.
"""

import os
from collections.abc import Callable, Mapping

from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.base import Provider
from spesometro_core.provider.mistral_provider import ProviderMistral

VARIABILE_PROVIDER = "VISION_PROVIDER"
PROVIDER_PREDEFINITO = "anthropic"
VARIABILE_PROVIDER_TESTO = "TEXT_PROVIDER"
PROVIDER_TESTO_PREDEFINITO = "mistral"


class ErroreConfigurazioneProvider(ValueError):
    """Configurazione del provider non valida. Il messaggio nomina la variabile, mai il valore
    di una chiave."""


# Nome del provider -> (variabile con la chiave, come costruirlo dalla chiave).
_FABBRICHE: dict[str, tuple[str, Callable[[str], Provider]]] = {
    "anthropic": ("ANTHROPIC_API_KEY", ProviderAnthropic),
    "mistral": ("MISTRAL_API_KEY", ProviderMistral),
}


def crea_provider(env: Mapping[str, str] | None = None) -> Provider:
    """Il provider di visione, da `VISION_PROVIDER`."""
    return _crea(env, VARIABILE_PROVIDER, PROVIDER_PREDEFINITO)


def crea_provider_testo(env: Mapping[str, str] | None = None) -> Provider:
    """Il provider di testo del matching, da `TEXT_PROVIDER`. Si chiama con `immagini=[]`."""
    return _crea(env, VARIABILE_PROVIDER_TESTO, PROVIDER_TESTO_PREDEFINITO)


def _crea(env: Mapping[str, str] | None, variabile: str, predefinito: str) -> Provider:
    env = os.environ if env is None else env
    nome = env.get(variabile) or predefinito
    if nome not in _FABBRICHE:
        ammessi = ", ".join(sorted(_FABBRICHE))
        raise ErroreConfigurazioneProvider(
            f"{variabile}={nome!r} non è un provider noto (ammessi: {ammessi})"
        )
    variabile_chiave, costruisci = _FABBRICHE[nome]
    chiave = env.get(variabile_chiave, "").strip()
    if not chiave:
        raise ErroreConfigurazioneProvider(
            f"{variabile_chiave} mancante: serve per {variabile}={nome}"
        )
    return costruisci(chiave)
