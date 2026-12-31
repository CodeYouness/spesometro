"""Ciò che le due pagine di caricamento hanno in comune (ADR 0044)."""

import asyncio

MB = 1024 * 1024
# Caricamenti che tengono i loro file in memoria nello stesso momento, scontrini e volantini
# insieme: il processo è uno, e ha 512 MB (ADR 0047).
CARICAMENTI_INSIEME = 1


def in_mb(byte: int) -> str:
    """Un limite come lo leggono i messaggi: «25 MB»."""
    return f"{byte // MB} MB"


def posti_di_caricamento() -> asyncio.Semaphore:
    """I posti del processo: li crea una volta `mount_ui` e li dà alle due pagine."""
    return asyncio.Semaphore(CARICAMENTI_INSIEME)
