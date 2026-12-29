"""Dal file caricato al `Job` di estrazione accodato.

`ricevi_scontrino` è l'unica ricezione dell'app: barra in basso, `/scontrini/carica` e
`/scontrini` passano di qui (`foto.py`).

Nel bucket va la foto come arriva dal telefono, già ridotta in larghezza quando serve
(`stile/static/foto.js`; ADR 0007, precisazione del 29/12), al percorso `<user_id>/<job_id>`: il
server non la tocca. Il `Job` si accoda solo dopo: un worker non può prenderlo prima che
l'originale sia nello Storage.

Prima dello Storage, dopo dimensione e formato, il doppione per impronta (`cerca_doppione`):
un file il cui scontrino è già salvato è respinto, uno con una bozza aperta porta a quella.
Poi i guardrail (ADR 0030).
"""

import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from spesometro_core.guardrail import NUOVO_SCONTRINO, messaggio_rifiuto
from spesometro_core.riduzione_immagine import e_heic, formato_ammesso
from spesometro_db import accoda
from spesometro_db.models import Job, Receipt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_web.guardrail import verifica_ammissione
from spesometro_web.limiti_file import MB, in_mb
from spesometro_web.salvataggio.esecuzione import TIPO_ESTRAZIONE
from spesometro_web.salvataggio.letture import ScontrinoSalvato, condizione_bozza_aperta
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

CHIAVE_IMPRONTA = "impronta"  # nel payload del `Job`
CONTENT_TYPE_IGNOTO = "application/octet-stream"
# SPEC §8: max 5 MB per foto scontrino, lo stesso limite del bucket `receipts`.
DIMENSIONE_MASSIMA_BYTE = 5 * MB


class Rifiuto(Enum):
    """Perché un file è respinto prima di toccare lo Storage; `messaggio` è per l'utente."""

    TROPPO_GRANDE = f"File troppo grande: il massimo è {in_mb(DIMENSIONE_MASSIMA_BYTE)}."
    HEIC = (
        "Questa foto è in un formato che non leggo (HEIC). "
        'Scattala da qui con "Fai una foto", oppure mandami uno screenshot.'
    )
    FORMATO_NON_ACCETTATO = (
        "Formato non accettato: carica una foto o uno screenshot JPEG, PNG o WEBP."
    )

    @property
    def messaggio(self) -> str:
        return self.value


def motivo_rifiuto(contenuto: bytes) -> Rifiuto | None:
    """`None` se il file si può caricare, altrimenti il motivo del rifiuto.

    Prima la dimensione, poi il formato riconosciuto dal contenuto (mai dall'estensione né dal
    content type dichiarato dal browser): JPEG, PNG o WEBP. Un PDF è un formato come gli altri;
    l'HEIC dei telefoni ha un messaggio suo, che dice cosa fare.
    """
    if len(contenuto) > DIMENSIONE_MASSIMA_BYTE:
        return Rifiuto.TROPPO_GRANDE
    if e_heic(contenuto):
        return Rifiuto.HEIC
    if formato_ammesso(contenuto) is None:
        return Rifiuto.FORMATO_NON_ACCETTATO
    return None


def impronta(contenuto: bytes) -> str:
    """sha256 esadecimale dei byte del file: la chiave della deduplica all'upload."""
    return hashlib.sha256(contenuto).hexdigest()


@dataclass(frozen=True, slots=True)
class GiaSalvato:
    """Lo scontrino di questo file è già salvato: il caricamento è respinto con data e totale."""

    salvato: ScontrinoSalvato


@dataclass(frozen=True, slots=True)
class BozzaGiaAperta:
    """Questo file ha già una bozza aperta: l'utente va alla pagina del suo `Job`."""

    job_id: uuid.UUID


type Doppione = GiaSalvato | BozzaGiaAperta


def doppione(salvato: ScontrinoSalvato | None, bozza_aperta: uuid.UUID | None) -> Doppione | None:
    """Che fare di un file, presi i risultati delle ricerche per impronta; `None`: procedi.

    `salvato` è il `Receipt` dell'utente con quell'impronta, `bozza_aperta` il `Job` della sua
    bozza aperta. Se ci sono entrambi vince lo scontrino salvato: il file non va estratto.
    """
    if salvato is not None:
        return GiaSalvato(salvato)
    if bozza_aperta is not None:
        return BozzaGiaAperta(bozza_aperta)
    return None


async def cerca_doppione(
    session_factory: async_sessionmaker[AsyncSession], *, user_id: uuid.UUID, contenuto: bytes
) -> Doppione | None:
    """Il doppione del file tra i dati dell'utente `user_id`, mai di altri; `None`: procedi.

    Cerca per impronta il `Receipt` dell'utente e la sua bozza aperta più vecchia (definizione
    in `letture`); `Job` falliti e bozze chiuse non contano. Nessun indice sull'impronta nel
    payload: con due utenti non serve (spec).
    """
    cercata = impronta(contenuto)
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(Receipt.data_ora, Receipt.totale)
                .where(Receipt.user_id == user_id, Receipt.impronta == cercata)
                .limit(1)
            )
        ).one_or_none()
        bozza_aperta = await session.scalar(
            select(Job.id)
            .where(
                condizione_bozza_aperta(),
                Job.user_id == user_id,
                Job.payload[CHIAVE_IMPRONTA].astext == cercata,
            )
            .order_by(Job.creato_il, Job.id)
            .limit(1)
        )
    salvato = None if riga is None else ScontrinoSalvato(data_ora=riga.data_ora, totale=riga.totale)
    return doppione(salvato, bozza_aperta)


def percorso_oggetto(user_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return f"{user_id}/{job_id}"


def payload_job(contenuto: bytes, user_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, Any]:
    return {CHIAVE_IMPRONTA: impronta(contenuto), "percorso": percorso_oggetto(user_id, job_id)}


async def carica_scontrino(
    session_factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    *,
    user_id: uuid.UUID,
    contenuto: bytes,
    content_type: str,
) -> uuid.UUID:
    """Originale nello Storage, poi il `Job` `pending`; restituisce l'id del `Job`.

    Se l'accodamento fallisce (database giù) l'originale non avrebbe un `Job` e la pulizia, che
    scorre i `Job`, non lo troverebbe mai: si elimina subito, best effort, e l'errore sale.
    `CancelledError` sale com'è.
    """
    job_id = uuid.uuid4()
    payload = payload_job(contenuto, user_id, job_id)
    await storage.carica(payload["percorso"], contenuto, content_type or CONTENT_TYPE_IGNOTO)
    try:
        return await accoda(
            session_factory, user_id=user_id, tipo=TIPO_ESTRAZIONE, payload=payload, job_id=job_id
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        await _elimina_orfano(storage, payload["percorso"], job_id=job_id)
        raise


@dataclass(frozen=True, slots=True)
class Accodato:
    """Il file è nello Storage e il suo `Job` in coda: l'utente va alla pagina del `Job`."""

    job_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Respinto:
    """Il file non va bene, o un guardrail lo ferma: `messaggio` è per l'utente."""

    messaggio: str


@dataclass(frozen=True, slots=True)
class NonRiuscito:
    """Storage o database giù: nessun `Job` accodato, nessun originale rimasto."""


type EsitoRicezione = Accodato | BozzaGiaAperta | GiaSalvato | Respinto | NonRiuscito


async def ricevi_scontrino(
    session_factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    *,
    user_id: uuid.UUID,
    contenuto: bytes,
    content_type: str,
    adesso: datetime,
) -> EsitoRicezione:
    """Una foto dell'utente `user_id`, dal file al `Job`. In ordine: file, doppione, guardrail,
    Storage, coda; il primo che dice di no ferma il resto e non lascia nulla dietro di sé.

    Non solleva, salvo `CancelledError`: nel log va solo il tipo dell'errore.
    """
    rifiuto = motivo_rifiuto(contenuto)
    if rifiuto is not None:
        return Respinto(rifiuto.messaggio)
    try:
        trovato = await cerca_doppione(session_factory, user_id=user_id, contenuto=contenuto)
        if trovato is not None:
            return trovato
        rifiutato = await verifica_ammissione(
            session_factory, user_id=user_id, richiesta=NUOVO_SCONTRINO, adesso=adesso
        )
        if rifiutato is not None:
            return Respinto(messaggio_rifiuto(rifiutato))
        job_id = await carica_scontrino(
            session_factory,
            storage,
            user_id=user_id,
            contenuto=contenuto,
            content_type=content_type,
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Caricamento non riuscito: %s", type(errore).__name__)
        return NonRiuscito()
    # Qui S6-3 registra l'azione «scontrino caricato»: non deve far fallire il caricamento.
    return Accodato(job_id)


async def _elimina_orfano(storage: Storage, percorso: str, *, job_id: uuid.UUID) -> None:
    try:
        await storage.elimina(percorso)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Solo l'id e il tipo: mai il percorso né dati dello scontrino.
        log.warning("Originale %s senza Job non eliminato (%s)", job_id, type(errore).__name__)
