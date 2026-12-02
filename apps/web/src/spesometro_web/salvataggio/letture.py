"""Letture per le pagine del salvataggio: sempre filtrate per l'utente della sessione."""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from spesometro_core import StatoJob
from spesometro_db.models import Job, Receipt
from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_web.salvataggio.caricamento import TIPO_ESTRAZIONE
from spesometro_web.salvataggio.esecuzione import CHIAVE_ESITO, EsitoBozza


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


@dataclass(frozen=True, slots=True)
class BozzaAperta:
    """Una bozza aperta come la elenca la home: il `Job`, il suo stato e, se c'è, la bozza."""

    id: uuid.UUID
    stato: str
    # La bozza da confermare (forma in `esecuzione.py`); `None` finché è in estrazione.
    risultato: dict[str, Any] | None = None


# Le bozze aperte di un utente: ciò che la home riceve da `mount_ui`.
type LetturaBozzeAperte = Callable[[uuid.UUID], Awaitable[Sequence[BozzaAperta]]]


def condizione_bozza_aperta() -> ColumnElement[bool]:
    """Bozza aperta: `Job` di estrazione `pending`, `running`, o `done` con esito `da_confermare`.

    L'unica definizione (spec, `Job` di estrazione): non sono aperte `failed` e `done` con
    esito `confermata`, `scartata`, `duplicata`, `scaduta`. Il filtro sull'utente resta a chi
    la usa.
    """
    return and_(
        Job.tipo == TIPO_ESTRAZIONE,
        or_(
            Job.stato.in_([StatoJob.PENDING.value, StatoJob.RUNNING.value]),
            and_(
                Job.stato == StatoJob.DONE.value,
                Job.risultato[CHIAVE_ESITO].astext == EsitoBozza.DA_CONFERMARE.value,
            ),
        ),
    )


async def bozze_aperte(
    session_factory: async_sessionmaker[AsyncSession], *, user_id: uuid.UUID
) -> list[BozzaAperta]:
    """Le bozze aperte dell'utente `user_id`, dalla più recente."""
    async with session_factory() as session:
        righe = (
            await session.execute(
                select(Job.id, Job.stato, Job.risultato)
                .where(condizione_bozza_aperta(), Job.user_id == user_id)
                .order_by(Job.creato_il.desc(), Job.id)
            )
        ).all()
    return [BozzaAperta(id=r.id, stato=r.stato, risultato=r.risultato) for r in righe]


def lettura_bozze_aperte(session_factory: async_sessionmaker[AsyncSession]) -> LetturaBozzeAperte:
    """La lettura vera delle bozze aperte, legata alla session factory dell'app."""

    async def leggi(user_id: uuid.UUID) -> list[BozzaAperta]:
        return await bozze_aperte(session_factory, user_id=user_id)

    return leggi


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
