"""Letture per le pagine del salvataggio: sempre filtrate per l'utente della sessione."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from spesometro_db.models import Job, Receipt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_web.salvataggio.caricamento import TIPO_ESTRAZIONE
from spesometro_web.salvataggio.esecuzione import CHIAVE_ESITO


@dataclass(frozen=True, slots=True)
class JobDiEstrazione:
    id: uuid.UUID
    stato: str
    # La bozza e il suo esito (forma in `esecuzione.py`); `None` finché il worker non finisce.
    risultato: dict[str, Any] | None = None

    @property
    def esito(self) -> str | None:
        """L'esito della bozza, se il `risultato` c'è."""
        return (self.risultato or {}).get(CHIAVE_ESITO)


@dataclass(frozen=True, slots=True)
class ScontrinoSalvato:
    """Ciò che la pagina dice di uno scontrino già salvato: data e ora come stampate, totale."""

    data_ora: datetime
    totale: Decimal


async def job_di_estrazione(
    session_factory: async_sessionmaker[AsyncSession], *, user_id: uuid.UUID, job_id: uuid.UUID
) -> JobDiEstrazione | None:
    """Il `Job` di estrazione `job_id` se è dell'utente `user_id`; altrimenti `None`.

    Un `Job` altrui e uno inesistente sono indistinguibili per chi chiama.
    """
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(Job.id, Job.stato, Job.risultato).where(
                    Job.id == job_id, Job.user_id == user_id, Job.tipo == TIPO_ESTRAZIONE
                )
            )
        ).one_or_none()
    if riga is None:
        return None
    return JobDiEstrazione(id=riga.id, stato=riga.stato, risultato=riga.risultato)


async def scontrino_salvato(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
) -> ScontrinoSalvato | None:
    """Data e totale del `Receipt` `receipt_id` se è dell'utente `user_id`; altrimenti `None`."""
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(Receipt.data_ora, Receipt.totale).where(
                    Receipt.id == receipt_id, Receipt.user_id == user_id
                )
            )
        ).one_or_none()
    return None if riga is None else ScontrinoSalvato(data_ora=riga.data_ora, totale=riga.totale)
