"""Letture per le pagine del salvataggio: sempre filtrate per l'utente della sessione."""

import uuid
from dataclasses import dataclass

from spesometro_db.models import Job
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_web.salvataggio.caricamento import TIPO_ESTRAZIONE


@dataclass(frozen=True, slots=True)
class JobDiEstrazione:
    id: uuid.UUID
    stato: str


async def job_di_estrazione(
    session_factory: async_sessionmaker[AsyncSession], *, user_id: uuid.UUID, job_id: uuid.UUID
) -> JobDiEstrazione | None:
    """Il `Job` di estrazione `job_id` se è dell'utente `user_id`; altrimenti `None`.

    Un `Job` altrui e uno inesistente sono indistinguibili per chi chiama.
    """
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(Job.id, Job.stato).where(
                    Job.id == job_id, Job.user_id == user_id, Job.tipo == TIPO_ESTRAZIONE
                )
            )
        ).one_or_none()
    return None if riga is None else JobDiEstrazione(id=riga.id, stato=riga.stato)
