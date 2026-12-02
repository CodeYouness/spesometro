"""Coda dei `Job` in Postgres con lease (SPEC §7, ADR 0020), indipendente dal tipo di lavoro.

L'istante corrente arriva sempre da chi chiama (`adesso`), così che i test spostino il tempo.
Le funzioni usano la `session_factory` ricevuta: nessun engine proprio (ADR 0001).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from spesometro_core import StatoJob
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.models import Job

DURATA_LEASE = timedelta(minutes=5)
TENTATIVI_MASSIMI = 3
ERRORE_LEASE_SCADUTO = "lease scaduto: tentativi esauriti"

type FabbricaSessioni = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class JobPreso:
    """Un `Job` appena preso da un worker: ciò che serve per eseguirlo."""

    id: uuid.UUID
    user_id: uuid.UUID
    tipo: str
    payload: dict[str, Any] | None
    tentativi: int


def stato_dopo_interruzione(tentativi_fatti: int) -> StatoJob:
    """Dove va un `Job` interrotto (lease scaduto o rimesso in coda) dati i tentativi fatti."""
    return StatoJob.PENDING if tentativi_fatti < TENTATIVI_MASSIMI else StatoJob.FAILED


async def accoda(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    tipo: str,
    payload: dict[str, Any] | None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Nuovo `Job` `pending`; restituisce il suo id.

    `job_id` facoltativo: per chi deve conoscere l'id prima dell'inserimento (per esempio il
    percorso dell'originale nello Storage, caricato prima che il `Job` diventi prendibile).
    """
    valori: dict[str, Any] = {"id": job_id} if job_id is not None else {}
    async with session_factory() as session, session.begin():
        return await session.scalar(
            insert(Job)
            .values(user_id=user_id, tipo=tipo, payload=payload, **valori)
            .returning(Job.id)
        )


async def prendi_prossimo(
    session_factory: FabbricaSessioni, tipi: Collection[str], *, adesso: datetime
) -> JobPreso | None:
    """Prende il `Job` `pending` più vecchio tra i `tipi` richiesti, o `None` se non ce n'è.

    `FOR UPDATE SKIP LOCKED`: due prese concorrenti non ottengono mai lo stesso `Job`.
    """
    candidato = (
        select(Job.id)
        .where(Job.stato == StatoJob.PENDING.value, Job.tipo.in_(list(tipi)))
        .order_by(Job.creato_il, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    async with session_factory() as session, session.begin():
        riga = (
            await session.execute(
                update(Job)
                .where(Job.id == candidato)
                .values(
                    stato=StatoJob.RUNNING.value,
                    tentativi=Job.tentativi + 1,
                    lease_scade_il=adesso + DURATA_LEASE,
                )
                .returning(Job.id, Job.user_id, Job.tipo, Job.payload, Job.tentativi)
            )
        ).one_or_none()
    if riga is None:
        return None
    return JobPreso(
        id=riga.id,
        user_id=riga.user_id,
        tipo=riga.tipo,
        payload=riga.payload,
        tentativi=riga.tentativi,
    )


async def completa(
    session_factory: FabbricaSessioni, job_id: uuid.UUID, risultato: dict[str, Any]
) -> None:
    """`done` con il `risultato`; il lease si azzera."""
    await _aggiorna(
        session_factory,
        job_id,
        stato=StatoJob.DONE.value,
        risultato=risultato,
        lease_scade_il=None,
    )


async def fallisci(
    session_factory: FabbricaSessioni,
    job_id: uuid.UUID,
    errore: str,
    *,
    risultato: dict[str, Any] | None = None,
) -> None:
    """`failed` subito con l'`errore`, qualunque sia il numero di tentativi.

    `risultato` facoltativo: ciò che il lavoro ha prodotto prima di fallire (per esempio il costo).
    """
    valori: dict[str, Any] = {"risultato": risultato} if risultato is not None else {}
    await _aggiorna(
        session_factory,
        job_id,
        stato=StatoJob.FAILED.value,
        errore=errore,
        lease_scade_il=None,
        **valori,
    )


async def rimetti_in_coda(
    session_factory: FabbricaSessioni, job_id: uuid.UUID, errore: str
) -> StatoJob:
    """Di nuovo `pending` se restano tentativi, altrimenti `failed` con l'`errore`.

    Restituisce lo stato in cui il `Job` è finito.
    """
    async with session_factory() as session, session.begin():
        tentativi = await session.scalar(
            select(Job.tentativi).where(Job.id == job_id).with_for_update()
        )
        if tentativi is None:
            raise LookupError(f"Job {job_id} inesistente")
        stato = stato_dopo_interruzione(tentativi)
        await session.execute(
            update(Job).where(Job.id == job_id).values(**_valori_interruzione(stato, errore))
        )
    return stato


async def libera_lease_scaduti(session_factory: FabbricaSessioni, *, adesso: datetime) -> int:
    """I `Job` `running` col lease scaduto tornano `pending`, o `failed` a tentativi esauriti.

    Restituisce quanti `Job` ha toccato.
    """
    async with session_factory() as session, session.begin():
        scaduti = (
            await session.execute(
                select(Job.id, Job.tentativi)
                .where(Job.stato == StatoJob.RUNNING.value, Job.lease_scade_il <= adesso)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for job_id, tentativi in scaduti:
            stato = stato_dopo_interruzione(tentativi)
            await session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(**_valori_interruzione(stato, ERRORE_LEASE_SCADUTO))
            )
    return len(scaduti)


def _valori_interruzione(stato: StatoJob, errore: str) -> dict[str, Any]:
    valori: dict[str, Any] = {"stato": stato.value, "lease_scade_il": None}
    if stato is StatoJob.FAILED:
        valori["errore"] = errore
    return valori


async def _aggiorna(session_factory: FabbricaSessioni, job_id: uuid.UUID, **valori: Any) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job_id).values(**valori))
