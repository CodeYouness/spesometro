"""Consumo per i guardrail, contato dalla tabella `job` (spec guardrail S4, ADR 0030).

Nessuna tabella e nessuna migrazione: spesa del giorno italiano dai `costo_usd` nel `risultato`
dei `Job` creati nel giorno (dell'utente e di tutti), `Job` LLM dell'utente nel giorno,
caricamenti negli ultimi 60 minuti. Le regole stanno in `spesometro_core.guardrail`; qui solo
la lettura. Il worker non la usa mai: ciò che è in coda finisce.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from spesometro_core.guardrail import (
    FINESTRA_CARICAMENTI,
    TIPI_CARICAMENTO,
    TIPI_JOB_LLM,
    Consumo,
    giorno_italiano,
)
from sqlalchemy import Numeric, and_, case, cast, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import Job

# `costo_usd` è una stringa decimale (`str(Decimal)`, anche in notazione scientifica) o un
# numero JSON; un valore mancante o non numerico conta 0, senza far fallire la somma.
_NUMERO = r"^[0-9]*\.?[0-9]+([eE][-+]?[0-9]{1,3})?$"


def _costo_del_job():
    testo = Job.risultato["costo_usd"].astext
    return case((testo.regexp_match(_NUMERO), cast(testo, Numeric)), else_=literal(0))


async def consumo(session: AsyncSession, *, user_id: uuid.UUID, adesso: datetime) -> Consumo:
    """Il consumo dell'utente all'istante `adesso`: il giorno è quello italiano di `adesso`
    (da mezzanotte a mezzanotte, convertito in UTC su `job.creato_il`); il costo di un `Job`
    creato ieri e finito oggi conta ieri. I caricamenti sono i `Job` di estrazione scontrino e di
    preparazione volantino creati dopo `adesso` − 60 minuti."""
    inizio, fine = giorno_italiano(adesso)
    costo = _costo_del_job()
    suo = Job.user_id == user_id
    giorno = (
        await session.execute(
            select(
                func.coalesce(func.sum(costo).filter(suo), 0),
                func.coalesce(func.sum(costo), 0),
                func.count().filter(and_(suo, Job.tipo.in_(TIPI_JOB_LLM))),
            ).where(Job.creato_il >= inizio, Job.creato_il < fine)
        )
    ).one()
    caricamenti = (
        await session.execute(
            select(func.count(), func.min(Job.creato_il)).where(
                suo,
                Job.tipo.in_(TIPI_CARICAMENTO),
                Job.creato_il > adesso - FINESTRA_CARICAMENTI,
            )
        )
    ).one()
    return Consumo(
        spesa_utente=Decimal(giorno[0]),
        spesa_globale=Decimal(giorno[1]),
        job_llm_oggi=giorno[2],
        caricamenti_ultima_ora=caricamenti[0],
        primo_caricamento=caricamenti[1],
    )
