"""Dal file caricato al `Job` di estrazione accodato.

Nel bucket va l'originale così come caricato, non ridotto (ADR 0007, precisazione del 2/12),
al percorso `<user_id>/<job_id>`. Il `Job` si accoda solo dopo: un worker non può prenderlo
prima che l'originale sia nello Storage.
"""

import hashlib
import uuid
from enum import Enum
from typing import Any

from spesometro_core.riduzione_immagine import formato_ammesso
from spesometro_db import accoda
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_web.storage import Storage

TIPO_ESTRAZIONE = "estrazione_scontrino"
CONTENT_TYPE_IGNOTO = "application/octet-stream"
# SPEC §8: max 5 MB per foto scontrino, lo stesso limite del bucket `receipts`.
DIMENSIONE_MASSIMA_BYTE = 5 * 1024 * 1024


class Rifiuto(Enum):
    """Perché un file è respinto prima di toccare lo Storage; `messaggio` è per l'utente."""

    TROPPO_GRANDE = "File troppo grande: il massimo è 5 MB."
    FORMATO_NON_ACCETTATO = (
        "Formato non accettato: carica una foto o uno screenshot JPEG, PNG o WEBP."
    )

    @property
    def messaggio(self) -> str:
        return self.value


def motivo_rifiuto(contenuto: bytes) -> Rifiuto | None:
    """`None` se il file si può caricare, altrimenti il motivo del rifiuto.

    Prima la dimensione, poi il formato riconosciuto dal contenuto (mai dall'estensione né dal
    content type dichiarato dal browser): JPEG, PNG o WEBP. Un PDF è un formato come gli altri.
    """
    if len(contenuto) > DIMENSIONE_MASSIMA_BYTE:
        return Rifiuto.TROPPO_GRANDE
    if formato_ammesso(contenuto) is None:
        return Rifiuto.FORMATO_NON_ACCETTATO
    return None


def impronta(contenuto: bytes) -> str:
    """sha256 esadecimale dei byte del file: la chiave della deduplica all'upload."""
    return hashlib.sha256(contenuto).hexdigest()


def percorso_oggetto(user_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return f"{user_id}/{job_id}"


def payload_job(contenuto: bytes, user_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, Any]:
    return {"impronta": impronta(contenuto), "percorso": percorso_oggetto(user_id, job_id)}


async def carica_scontrino(
    session_factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    *,
    user_id: uuid.UUID,
    contenuto: bytes,
    content_type: str,
) -> uuid.UUID:
    """Originale nello Storage, poi il `Job` `pending`; restituisce l'id del `Job`."""
    job_id = uuid.uuid4()
    payload = payload_job(contenuto, user_id, job_id)
    await storage.carica(payload["percorso"], contenuto, content_type or CONTENT_TYPE_IGNOTO)
    return await accoda(
        session_factory, user_id=user_id, tipo=TIPO_ESTRAZIONE, payload=payload, job_id=job_id
    )
