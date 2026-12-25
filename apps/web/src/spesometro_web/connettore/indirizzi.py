"""Indirizzi del connettore MCP (ADR 0038): il nostro, da `MCP_INDIRIZZO`, e quelli di ritorno
ammessi dopo il consenso."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

PERCORSO_MCP = "/mcp"
PERCORSO_CONSENSO = "/collega"
PERCORSO_COLLEGAMENTI = "/collegamenti"

RITORNI_ESATTI = frozenset(
    {
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
        "https://chatgpt.com/connector_platform_oauth_redirect",
    }
)
_RITORNO_CHATGPT = re.compile(r"https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]{1,128}")
_HOST_LOCALI = frozenset({"localhost", "127.0.0.1", "::1"})
MASSIMO_RITORNI = 5
LUNGHEZZA_RITORNO = 512


@dataclass(frozen=True, slots=True)
class IndirizzoConnettore:
    """`base` senza barra finale, es. `https://spesometro.example`."""

    base: str

    @property
    def risorsa(self) -> str:
        return self.base + PERCORSO_MCP

    @property
    def host(self) -> str:
        return urlsplit(self.base).netloc


def indirizzo_connettore(valore: str) -> IndirizzoConnettore:
    """Solo origine `https` (o `http` su un host locale, per lo sviluppo); altrimenti
    `ValueError`."""
    base = valore.strip().rstrip("/")
    parti = urlsplit(base)
    schema_ok = parti.scheme == "https" or (
        parti.scheme == "http" and parti.hostname in _HOST_LOCALI
    )
    if (
        not schema_ok
        or not parti.hostname
        or "@" in parti.netloc
        or base != (f"{parti.scheme}://{parti.netloc}")
    ):
        raise ValueError("serve un'origine https, senza percorso")
    return IndirizzoConnettore(base.lower())


def _locale(uri: str) -> tuple[str, str, str] | None:
    """Host, percorso e query di un ritorno sul computer dell'utente (RFC 8252); la porta non
    conta, perché cambia a ogni avvio. `None` se non è un ritorno locale ammesso."""
    try:
        parti = urlsplit(uri)
        _ = parti.port
    except ValueError:
        return None
    if parti.scheme != "http" or parti.hostname not in _HOST_LOCALI:
        return None
    if "@" in parti.netloc or "\\" in uri or parti.fragment:
        return None
    return parti.hostname, parti.path, parti.query


def ritorno_locale(uri: str) -> bool:
    return _locale(uri) is not None


def ritorno_ammesso(uri: str) -> bool:
    return len(uri) <= LUNGHEZZA_RITORNO and (
        uri in RITORNI_ESATTI or _RITORNO_CHATGPT.fullmatch(uri) is not None or ritorno_locale(uri)
    )


def ritorno_registrato(uri: str, registrati: Sequence[str]) -> bool:
    """`uri` è tra quelli del client? Esatto, o a meno della porta se è locale."""
    if uri in registrati:
        return True
    locale = _locale(uri)
    return locale is not None and any(_locale(r) == locale for r in registrati)
