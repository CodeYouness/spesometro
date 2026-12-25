"""Token opachi del connettore MCP (ADR 0038): `tipo.collegamento.generazione.mac`.

Il MAC usa una chiave derivata dal segreto del server e il `sale` del collegamento, che sta nel
database: per falsificare un token servono tutti e due, e nel database non c'è nessun token. Lo
stesso collegamento alla stessa generazione dà sempre gli stessi token: così una risposta persa
si può ripetere senza ruotare di nuovo.
"""

import hashlib
import hmac
import uuid
from dataclasses import dataclass
from enum import StrEnum

# Etichetta della derivazione: la stessa chiave non serve mai a due usi.
_USO_DELLA_CHIAVE = b"spesometro/connettore-mcp/v1"


class TipoGettone(StrEnum):
    ACCESSO = "spa"
    RINNOVO = "spr"


@dataclass(frozen=True, slots=True)
class Gettone:
    """Un token letto ma non ancora verificato."""

    tipo: TipoGettone
    collegamento: uuid.UUID
    generazione: int
    mac: str


def chiave_dei_gettoni(segreto: str) -> bytes:
    return hmac.new(segreto.encode(), _USO_DELLA_CHIAVE, hashlib.sha256).digest()


def _mac(
    chiave: bytes, tipo: TipoGettone, collegamento: uuid.UUID, generazione: int, sale: str
) -> str:
    messaggio = f"{tipo.value}.{collegamento.hex}.{generazione}.{sale}".encode()
    return hmac.new(chiave, messaggio, hashlib.sha256).hexdigest()


def componi(
    chiave: bytes, tipo: TipoGettone, *, collegamento: uuid.UUID, generazione: int, sale: str
) -> str:
    mac = _mac(chiave, tipo, collegamento, generazione, sale)
    return f"{tipo.value}.{collegamento.hex}.{generazione}.{mac}"


def leggi(testo: str, tipo: TipoGettone) -> Gettone | None:
    """Le parti di un token del `tipo` atteso; `None` se la forma non torna."""
    parti = testo.split(".")
    if len(parti) != 4 or parti[0] != tipo.value or len(testo) > 200:
        return None
    _, collegamento, generazione, mac = parti
    if not (generazione.isascii() and generazione.isdigit() and len(generazione) <= 9):
        return None
    if not mac.isascii():
        return None
    try:
        return Gettone(tipo, uuid.UUID(hex=collegamento), int(generazione), mac)
    except ValueError:
        return None


def autentico(gettone: Gettone, chiave: bytes, sale: str) -> bool:
    atteso = _mac(chiave, gettone.tipo, gettone.collegamento, gettone.generazione, sale)
    return hmac.compare_digest(atteso, gettone.mac)
