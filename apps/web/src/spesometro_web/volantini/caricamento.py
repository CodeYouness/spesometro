"""Dai file caricati al `Job` di preparazione accodato (spec del salvataggio dei volantini).

Un volantino è un PDF (fino a 25 MB) oppure una o più immagini di pagina (JPEG, PNG, WEBP; fino a 5
MB ciascuna, al più 60), mai le due cose insieme, e 40 MB in tutto. Il formato si riconosce dal
contenuto, mai dall'estensione. Le immagini si ordinano per nome del file: è l'ordine delle pagine.
Nel bucket `flyers` i file vanno così come caricati, ai percorsi `<user_id>/<job_id>/originale.pdf`
e `<user_id>/<job_id>/pagina-NNN`; il `Job` si accoda solo dopo, così un worker non lo prende prima
che i file ci siano.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from spesometro_core.offerte_volantino import impronta_immagini, impronta_pdf
from spesometro_core.riduzione_immagine import formato_ammesso
from spesometro_core.testata_volantino import PAGINE_MASSIME
from spesometro_db import accoda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.models import Job
from spesometro_db.volantini import (
    CHIAVE_IMPRONTA,
    CHIAVE_PAGINE,
    TIPO_PREPARAZIONE,
    VolantinoSalvato,
    preparazione_aperta,
    volantino_con_impronta,
)
from sqlalchemy import select

from spesometro_web.limiti_file import MB, in_mb
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

PDF_MASSIMO_BYTE = 25 * MB
IMMAGINE_MASSIMA_BYTE = 5 * MB
# Tutto un caricamento, su ogni rotta dell'app (`FastAPI(max_body_size=...)`, ADR 0044).
CARICAMENTO_MASSIMO_BYTE = 40 * MB
CONTENT_TYPE = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
CONTENT_TYPE_PDF = "application/pdf"
# L'intestazione di un PDF sta all'inizio del file: basta il primo pezzo per riconoscerlo.
INIZIO_BYTE = 1024
FORMATO_PDF = "pdf"
FORMATO_IMMAGINI = "immagini"


@dataclass(frozen=True, slots=True)
class FileCaricato:
    nome: str
    contenuto: bytes


class FileInArrivo(Protocol):
    """Un file ricevuto e non ancora letto (`ui.upload.FileUpload`)."""

    name: str

    def size(self) -> int: ...

    async def read(self) -> bytes: ...

    def iterate(self, *, chunk_size: int) -> AsyncIterator[bytes]: ...


class Rifiuto(Enum):
    """Perché un caricamento è respinto prima dello Storage; `messaggio` è per l'utente."""

    NESSUN_FILE = "Scegli il PDF del volantino o le immagini delle pagine."
    FORMATO_NON_ACCETTATO = "Formato non accettato: carica un PDF oppure immagini JPEG, PNG o WEBP."
    PDF_E_IMMAGINI = "Carica un solo PDF oppure solo immagini, non entrambi."
    PIU_PDF = "Carica un PDF alla volta."
    PDF_TROPPO_GRANDE = f"PDF troppo grande: il massimo è {in_mb(PDF_MASSIMO_BYTE)}."
    IMMAGINE_TROPPO_GRANDE = (
        f"Immagine troppo grande: il massimo è {in_mb(IMMAGINE_MASSIMA_BYTE)} per pagina."
    )
    TROPPE_PAGINE = f"Troppe pagine: il massimo è {PAGINE_MASSIME} per volantino."
    TROPPO_GRANDE_IN_TUTTO = (
        f"Troppi MB in una volta: il massimo è {in_mb(CARICAMENTO_MASSIMO_BYTE)} in tutto."
    )

    @property
    def messaggio(self) -> str:
        return self.value


def _e_pdf(contenuto: bytes) -> bool:
    return contenuto.lstrip()[:5] == b"%PDF-"


@dataclass(frozen=True, slots=True)
class VolantinoCaricato:
    """I file accettati: un PDF, oppure le immagini nell'ordine dei nomi."""

    formato: str
    file: tuple[FileCaricato, ...]

    @property
    def impronta(self) -> str:
        if self.formato == FORMATO_PDF:
            return impronta_pdf(self.file[0].contenuto)
        return impronta_immagini(f.contenuto for f in self.file)


def accetta(file: Sequence[FileCaricato]) -> VolantinoCaricato | Rifiuto:
    """Il volantino dai file caricati, o il motivo del rifiuto (funzione pura).

    Il tetto di 60 pagine di un PDF si controlla dopo la rasterizzazione, nel `Job`.
    """
    if not file:
        return Rifiuto.NESSUN_FILE
    pdf = [f for f in file if _e_pdf(f.contenuto)]
    if pdf:
        if len(pdf) < len(file):
            return Rifiuto.PDF_E_IMMAGINI
        if len(pdf) > 1:
            return Rifiuto.PIU_PDF
        if len(pdf[0].contenuto) > PDF_MASSIMO_BYTE:
            return Rifiuto.PDF_TROPPO_GRANDE
        return VolantinoCaricato(FORMATO_PDF, (pdf[0],))
    if len(file) > PAGINE_MASSIME:
        return Rifiuto.TROPPE_PAGINE
    for f in file:
        if len(f.contenuto) > IMMAGINE_MASSIMA_BYTE:
            return Rifiuto.IMMAGINE_TROPPO_GRANDE
        if formato_ammesso(f.contenuto) is None:
            return Rifiuto.FORMATO_NON_ACCETTATO
    return VolantinoCaricato(
        FORMATO_IMMAGINI, tuple(sorted(file, key=lambda f: ordine_naturale(f.nome)))
    )


def rifiuto_dalle_dimensioni(dimensioni: Sequence[int]) -> Rifiuto | None:
    """Ciò che si può respingere da numero e dimensioni dei file, senza leggerli."""
    if len(dimensioni) > PAGINE_MASSIME:
        return Rifiuto.TROPPE_PAGINE
    if any(d > PDF_MASSIMO_BYTE for d in dimensioni):
        return Rifiuto.PDF_TROPPO_GRANDE
    if sum(dimensioni) > CARICAMENTO_MASSIMO_BYTE:
        return Rifiuto.TROPPO_GRANDE_IN_TUTTO
    return None


async def _inizia_da_pdf(file: FileInArrivo) -> bool:
    async for inizio in file.iterate(chunk_size=INIZIO_BYTE):
        return _e_pdf(inizio)
    return False


async def leggi_volantino(file: Sequence[FileInArrivo]) -> VolantinoCaricato | Rifiuto:
    """I file ricevuti come volantino, o il motivo del rifiuto: prima numero e dimensioni, poi un
    file alla volta, fermandosi al primo che non va. Un file oltre il limite delle immagini si
    legge solo se comincia come un PDF. I limiti del componente valgono solo nel browser: qui
    decide il server."""
    rifiuto = rifiuto_dalle_dimensioni([f.size() for f in file])
    if rifiuto is not None:
        return rifiuto
    letti: list[FileCaricato] = []
    for f in file:
        if f.size() > IMMAGINE_MASSIMA_BYTE and not await _inizia_da_pdf(f):
            return Rifiuto.IMMAGINE_TROPPO_GRANDE
        letto = FileCaricato(f.name, await f.read())
        da_solo = accetta([letto])
        if isinstance(da_solo, Rifiuto):
            return da_solo
        letti.append(letto)
    return accetta(letti)


def ordine_naturale(nome: str) -> tuple[tuple[int, int | str], ...]:
    """Chiave d'ordine dei nomi dei file: le cifre contano come numeri (`pag2` prima di
    `pag10`), le lettere senza maiuscole; a parità decide il nome com'è."""
    pezzi = re.split(r"(\d+)", nome.casefold())
    chiave = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pezzi if p)
    return (*chiave, (1, nome))


def percorso_pagina(user_id: uuid.UUID, job_id: uuid.UUID, numero: int) -> str:
    return f"{user_id}/{job_id}/pagina-{numero:03d}"


def percorso_pdf(user_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return f"{user_id}/{job_id}/originale.pdf"


def payload_preparazione(
    volantino: VolantinoCaricato, user_id: uuid.UUID, job_id: uuid.UUID
) -> dict[str, Any]:
    """Impronta, formato e percorsi dei file: il PDF, o le immagini nell'ordine delle pagine."""
    if volantino.formato == FORMATO_PDF:
        pdf, pagine = percorso_pdf(user_id, job_id), []
    else:
        pdf = None
        pagine = [percorso_pagina(user_id, job_id, n) for n in range(1, len(volantino.file) + 1)]
    return {
        CHIAVE_IMPRONTA: volantino.impronta,
        "formato": volantino.formato,
        "pdf": pdf,
        CHIAVE_PAGINE: pagine,
    }


@dataclass(frozen=True, slots=True)
class GiaSalvato:
    """Lo stesso volantino è già salvato: il caricamento è respinto con catena e validità."""

    volantino: VolantinoSalvato


@dataclass(frozen=True, slots=True)
class PreparazioneGiaAperta:
    """Lo stesso volantino ha una preparazione aperta: si riapre quella."""

    job_id: uuid.UUID


type Doppione = GiaSalvato | PreparazioneGiaAperta


async def cerca_doppione(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, impronta: str
) -> Doppione | None:
    """Il doppione per impronta tra i dati dell'utente, mai di altri; `None`: procedi. Vince il
    `Flyer` salvato sulla preparazione aperta. Lo stesso file su un altro account non è un
    doppione: alla conferma può valere come riuso della lettura (`volantino_da_riusare`, ADR
    0036), che è un'altra cosa."""
    async with session_factory() as session:
        salvato = await volantino_con_impronta(session, user_id=user_id, impronta=impronta)
        if salvato is not None:
            return GiaSalvato(salvato)
        aperta = await session.scalar(
            select(Job.id)
            .where(
                preparazione_aperta(),
                Job.user_id == user_id,
                Job.payload[CHIAVE_IMPRONTA].astext == impronta,
            )
            .order_by(Job.creato_il, Job.id)
            .limit(1)
        )
    return None if aperta is None else PreparazioneGiaAperta(aperta)


async def carica_volantino(
    session_factory: FabbricaSessioni,
    storage: Storage,
    *,
    user_id: uuid.UUID,
    volantino: VolantinoCaricato,
) -> uuid.UUID:
    """File nel bucket, poi il `Job` `pending` di preparazione; restituisce il suo id.

    Se un caricamento o l'accodamento falliscono, i file già caricati si eliminano (best
    effort) e l'errore sale: un file senza `Job` non lo troverebbe nessuna pulizia.
    """
    job_id = uuid.uuid4()
    payload = payload_preparazione(volantino, user_id, job_id)
    destinazioni = [payload["pdf"]] if payload["pdf"] else payload[CHIAVE_PAGINE]
    caricati: list[str] = []
    try:
        for percorso, f in zip(destinazioni, volantino.file, strict=True):
            tipo = (
                CONTENT_TYPE_PDF
                if volantino.formato == FORMATO_PDF
                else CONTENT_TYPE[formato_ammesso(f.contenuto) or "JPEG"]
            )
            await storage.carica(percorso, f.contenuto, tipo)
            caricati.append(percorso)
        return await accoda(
            session_factory,
            user_id=user_id,
            tipo=TIPO_PREPARAZIONE,
            payload=payload,
            job_id=job_id,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        await elimina_file(storage, caricati, job_id=job_id)
        raise


async def elimina_file(storage: Storage, percorsi: Sequence[str], *, job_id: uuid.UUID) -> bool:
    """Elimina i file (best effort); `True` se tutti eliminati. Un errore resta qui, nel log
    solo l'id del `Job` e il tipo: le pulizie riprovano."""
    tutti = True
    for percorso in percorsi:
        try:
            await storage.elimina(percorso)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            tutti = False
            log.warning("Job %s: file non eliminato (%s)", job_id, type(errore).__name__)
    return tutti
