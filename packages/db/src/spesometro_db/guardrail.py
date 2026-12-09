"""Consumo per i guardrail, contato dalla tabella `job` e dai messaggi della chat (spec
guardrail S4, ADR 0030 e 0031).

Nessuna tabella e nessuna migrazione: spesa del giorno italiano dai `costo_usd` nel `risultato`
dei `Job` creati nel giorno più i `costo_usd` dei `chat_message` creati nel giorno (dell'utente e
di tutti), `Job` della quota (`TIPI_JOB_QUOTA`) dell'utente nel giorno, caricamenti negli
ultimi 60 minuti, domande in chat dell'utente nel giorno. Le regole stanno in
`spesometro_core.guardrail`; qui la lettura e il `log.warning` al primo rifiuto del giorno per
tetto di spesa. Il worker non la usa mai: ciò che è in coda finisce.
"""

import logging
import uuid
from datetime import date, datetime
from decimal import Decimal

from spesometro_core.enumerazioni import RuoloChat
from spesometro_core.guardrail import (
    FINESTRA_CARICAMENTI,
    FUSO_DEI_LIMITI,
    TIPI_CARICAMENTO,
    TIPI_JOB_QUOTA,
    Consumo,
    Motivo,
    Rifiutato,
    giorno_italiano,
)
from sqlalchemy import Numeric, and_, case, cast, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import ChatMessage, Job

log = logging.getLogger(__name__)

# `costo_usd` è una stringa decimale (`str(Decimal)`, anche in notazione scientifica) o un
# numero JSON; un valore mancante o non numerico conta 0, senza far fallire la somma.
_NUMERO = r"^[0-9]*\.?[0-9]+([eE][-+]?[0-9]{1,3})?$"


def _costo_del_job():
    testo = Job.risultato["costo_usd"].astext
    return case((testo.regexp_match(_NUMERO), cast(testo, Numeric)), else_=literal(0))


async def consumo(session: AsyncSession, *, user_id: uuid.UUID, adesso: datetime) -> Consumo:
    """Il consumo dell'utente all'istante `adesso`: il giorno è quello italiano di `adesso`
    (da mezzanotte a mezzanotte, convertito in UTC su `job.creato_il` e `chat_message.creato_il`);
    il costo di un `Job` creato ieri e finito oggi conta ieri. La spesa somma `Job` e messaggi
    della chat (costo mancante = 0); le domande sono i messaggi `utente` dell'utente nel giorno.
    I caricamenti sono i `Job` di estrazione scontrino e di preparazione volantino creati dopo
    `adesso` − 60 minuti."""
    inizio, fine = giorno_italiano(adesso)
    costo = _costo_del_job()
    suo = Job.user_id == user_id
    giorno = (
        await session.execute(
            select(
                func.coalesce(func.sum(costo).filter(suo), 0),
                func.coalesce(func.sum(costo), 0),
                func.count().filter(and_(suo, Job.tipo.in_(TIPI_JOB_QUOTA))),
            ).where(Job.creato_il >= inizio, Job.creato_il < fine)
        )
    ).one()
    suo_messaggio = ChatMessage.user_id == user_id
    costo_messaggio = func.coalesce(ChatMessage.costo_usd, 0)
    chat = (
        await session.execute(
            select(
                func.coalesce(func.sum(costo_messaggio).filter(suo_messaggio), 0),
                func.coalesce(func.sum(costo_messaggio), 0),
                func.count().filter(
                    and_(suo_messaggio, ChatMessage.ruolo == RuoloChat.UTENTE.value)
                ),
            ).where(ChatMessage.creato_il >= inizio, ChatMessage.creato_il < fine)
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
        spesa_utente=Decimal(giorno[0]) + Decimal(chat[0]),
        spesa_globale=Decimal(giorno[1]) + Decimal(chat[1]),
        job_quota_oggi=giorno[2],
        caricamenti_ultima_ora=caricamenti[0],
        primo_caricamento=caricamenti[1],
        domande_oggi=chat[2],
    )


# I tetti di spesa già segnalati nel log oggi (1 processo): il primo rifiuto e basta, per tutti
# gli ingressi (pagine e chat). Tiene solo il giorno corrente: al cambio di giorno si svuota.
_segnalati: set[tuple[Motivo, uuid.UUID | None, date]] = set()


def segnala_rifiuto(rifiuto: Rifiutato, *, user_id: uuid.UUID, adesso: datetime) -> None:
    """`log.warning` al primo rifiuto del giorno per tetto di spesa: tipo di limite, utente e
    spesa, nessun dato degli scontrini né delle domande. Il tetto globale una volta per tutti."""
    if not rifiuto.per_spesa:
        return
    giorno = adesso.astimezone(FUSO_DEI_LIMITI).date()
    chiave = (rifiuto.motivo, None if rifiuto.motivo is Motivo.TETTO_GLOBALE else user_id, giorno)
    if chiave in _segnalati:
        return
    if any(vecchia[2] != giorno for vecchia in _segnalati):
        _segnalati.clear()
    _segnalati.add(chiave)
    log.warning(
        "Guardrail: %s raggiunto (utente %s, spesa %s USD)",
        rifiuto.motivo.value,
        user_id,
        rifiuto.spesa,
    )
