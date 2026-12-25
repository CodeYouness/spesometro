"""Connettore MCP: Spesometro dentro Claude e ChatGPT (ADR 0038)."""

from spesometro_web.connettore.pagine import registra_pagine
from spesometro_web.connettore.server import Connettore

__all__ = ["Connettore", "registra_pagine"]
