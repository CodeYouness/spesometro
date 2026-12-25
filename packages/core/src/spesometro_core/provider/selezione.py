"""Scelta del provider da una variabile d'ambiente e dalla chiave corrispondente.

Due usi indipendenti: la visione da `VISION_PROVIDER` (default `anthropic`, SPEC §3.2) e il
modello di testo del matching da `TEXT_PROVIDER` (default `anthropic`, cioè Haiku 5.5 con effort
`xhigh`: SPEC §3.3, ADR 0021 e 0027). Il modello della chat da `CHAT_PROVIDER` (default
`mistral`, precisazione dell'ADR 0031); gli embedding restano sempre Mistral.
Pensata per l'avvio dell'app e dell'eval: un valore sconosciuto o una chiave mancante danno
errore subito, non alla prima chiamata. Per aggiungere un provider basta una voce in `_FABBRICHE`.
"""

import os
from collections.abc import Callable, Mapping

from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.base import Provider
from spesometro_core.provider.chat import ProviderChat
from spesometro_core.provider.mistral_provider import ProviderMistral

VARIABILE_PROVIDER = "VISION_PROVIDER"
PROVIDER_PREDEFINITO = "anthropic"
VARIABILE_PROVIDER_TESTO = "TEXT_PROVIDER"
PROVIDER_TESTO_PREDEFINITO = "anthropic"
# Il matching con Haiku 5.5 ragiona più dell'estrazione: su 6 giri del golden set F1 prodotto
# 86% ± 3,5 con `xhigh` contro 72% ± 14 con `medium`, a ~0,035 USD a rigioco (ADR 0027).
EFFORT_TESTO_ANTHROPIC = "xhigh"
# Con `xhigh` una risposta può durare più dei 60 s dell'estrazione. Un solo retry: due tentativi
# interi stanno nel lease del `Job` (5 minuti) finché bastano i blocchi mandati insieme (32 righe
# al modello); poi è la coda a ritentare.
TIMEOUT_TESTO_ANTHROPIC_S = 120.0
MAX_RETRY_TESTO_ANTHROPIC = 1
VARIABILE_PROVIDER_CHAT = "CHAT_PROVIDER"
PROVIDER_CHAT_PREDEFINITO = "mistral"


class ErroreConfigurazioneProvider(ValueError):
    """Configurazione del provider non valida. Il messaggio nomina la variabile, mai il valore
    di una chiave."""


# Nome del provider -> (variabile con la chiave, come costruirlo dalla chiave).
_FABBRICHE: dict[str, tuple[str, Callable[[str], Provider]]] = {
    "anthropic": ("ANTHROPIC_API_KEY", ProviderAnthropic),
    "mistral": ("MISTRAL_API_KEY", ProviderMistral),
}
_FABBRICHE_TESTO: dict[str, tuple[str, Callable[[str], Provider]]] = {
    **_FABBRICHE,
    "anthropic": (
        "ANTHROPIC_API_KEY",
        lambda chiave: ProviderAnthropic(
            chiave,
            effort=EFFORT_TESTO_ANTHROPIC,
            timeout_s=TIMEOUT_TESTO_ANTHROPIC_S,
            max_retry=MAX_RETRY_TESTO_ANTHROPIC,
        ),
    ),
}


_FABBRICHE_CHAT: dict[str, tuple[str, Callable[[str], ProviderChat]]] = {
    "anthropic": ("ANTHROPIC_API_KEY", ProviderAnthropic),
    "mistral": ("MISTRAL_API_KEY", ProviderMistral),
}

PROVIDER_CHAT_AMMESSI = frozenset(_FABBRICHE_CHAT)


def crea_provider(env: Mapping[str, str] | None = None) -> Provider:
    """Il provider di visione, da `VISION_PROVIDER`."""
    return _crea(env, VARIABILE_PROVIDER, PROVIDER_PREDEFINITO, _FABBRICHE)


def crea_provider_testo(env: Mapping[str, str] | None = None) -> Provider:
    """Il provider di testo del matching, da `TEXT_PROVIDER`. Si chiama con `immagini=[]`."""
    return _crea(env, VARIABILE_PROVIDER_TESTO, PROVIDER_TESTO_PREDEFINITO, _FABBRICHE_TESTO)


def crea_provider_chat(env: Mapping[str, str] | None = None) -> ProviderChat:
    """Il modello della chat, da `CHAT_PROVIDER` (default `mistral`). Gli embedding non passano
    di qui: sono sempre `ProviderMistral`."""
    return _crea(env, VARIABILE_PROVIDER_CHAT, PROVIDER_CHAT_PREDEFINITO, _FABBRICHE_CHAT)


def _crea[T](
    env: Mapping[str, str] | None,
    variabile: str,
    predefinito: str,
    fabbriche: Mapping[str, tuple[str, Callable[[str], T]]],
) -> T:
    env = os.environ if env is None else env
    nome = env.get(variabile) or predefinito
    if nome not in fabbriche:
        ammessi = ", ".join(sorted(fabbriche))
        raise ErroreConfigurazioneProvider(
            f"{variabile}={nome!r} non è un provider noto (ammessi: {ammessi})"
        )
    variabile_chiave, costruisci = fabbriche[nome]
    chiave = env.get(variabile_chiave, "").strip()
    if not chiave:
        raise ErroreConfigurazioneProvider(
            f"{variabile_chiave} mancante: serve per {variabile}={nome}"
        )
    return costruisci(chiave)
