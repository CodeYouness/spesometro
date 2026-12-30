"""Letture per le pagine del salvataggio: sempre filtrate per l'utente della sessione."""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from spesometro_core import StatoJob
from spesometro_db.coda import condizione_da_chiudere
from spesometro_db.models import Job, Receipt
from spesometro_db.volantini import TIPO_MATCHING_OFFERTE_VALIDE
from sqlalchemy import ColumnElement, and_, case, exists, null, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_web.matching.esecuzione import CHIAVE_RECEIPT_ID, TIPO_MATCHING
from spesometro_web.salvataggio.esecuzione import CHIAVE_ESITO, TIPO_ESTRAZIONE, EsitoBozza

# Quanti lavori elenca `/scontrini`, e per quanto ricorda quelli finiti male.
LAVORI_IN_ELENCO = 50
MEMORIA_DEI_NON_RIUSCITI = timedelta(days=14)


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


@dataclass(frozen=True, slots=True)
class LavoroInElenco:
    """Uno scontrino non ancora salvato, come lo elenca `/scontrini`."""

    id: uuid.UUID
    stato: str
    esito: str | None
    creato_il: datetime
    # Solo per una bozza da confermare.
    risultato: dict[str, Any] | None = None


# Le bozze aperte di un utente: ciò che la home riceve da `mount_ui`.
type LetturaBozzeAperte = Callable[[uuid.UUID], Awaitable[Sequence[BozzaAperta]]]


def condizione_bozza_aperta() -> ColumnElement[bool]:
    """Bozza aperta: `Job` di estrazione `pending`, `running`, o `done` con esito `da_confermare`.

    Non sono aperte `failed` e `done` con esito `confermata`, `scartata`, `duplicata`,
    `scaduta`. Il filtro sull'utente resta a chi la usa.
    """
    return condizione_da_chiudere(TIPO_ESTRAZIONE)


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


async def lavori_in_elenco(
    session_factory: async_sessionmaker[AsyncSession], *, user_id: uuid.UUID, adesso: datetime
) -> list[LavoroInElenco]:
    """Le bozze aperte dell'utente, più ciò che negli ultimi 14 giorni non si è letto o è
    scaduto; dalla più recente, al più 50. Scartate, duplicate e confermate non ci sono.

    La riusa S6-4 per ricordare nell'email le bozze da confermare.
    """
    esito = Job.risultato[CHIAVE_ESITO].astext
    non_riuscito = and_(
        Job.tipo == TIPO_ESTRAZIONE,
        Job.creato_il >= adesso - MEMORIA_DEI_NON_RIUSCITI,
        or_(
            Job.stato == StatoJob.FAILED.value,
            and_(Job.stato == StatoJob.DONE.value, esito == EsitoBozza.SCADUTA.value),
        ),
    )
    bozza = case((esito == EsitoBozza.DA_CONFERMARE.value, Job.risultato), else_=null())
    async with session_factory() as session:
        righe = await session.execute(
            select(Job.id, Job.stato, esito.label("esito"), Job.creato_il, bozza.label("bozza"))
            .where(Job.user_id == user_id, or_(condizione_bozza_aperta(), non_riuscito))
            .order_by(Job.creato_il.desc(), Job.id)
            .limit(LAVORI_IN_ELENCO)
        )
        return [LavoroInElenco(*riga) for riga in righe]


async def abbinamento_in_corso(
    session_factory: async_sessionmaker[AsyncSession], *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> bool:
    """I prodotti dello scontrino si stanno ancora riconoscendo, o le offerte dell'utente si
    stanno riabbinando ai gruppi nuovi che ne sono nati."""
    async with session_factory() as session:
        return bool(
            await session.scalar(
                select(
                    exists().where(
                        Job.user_id == user_id,
                        Job.stato.in_([StatoJob.PENDING.value, StatoJob.RUNNING.value]),
                        or_(
                            and_(
                                Job.tipo == TIPO_MATCHING,
                                Job.payload[CHIAVE_RECEIPT_ID].astext == str(receipt_id),
                            ),
                            Job.tipo == TIPO_MATCHING_OFFERTE_VALIDE,
                        ),
                    )
                )
            )
        )
