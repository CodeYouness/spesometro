"""Consumo per i guardrail, contato dalla tabella `job` e dai messaggi della chat (spec
guardrail S4, ADR 0030 e 0031).

Nessuna tabella e nessuna migrazione. Tre letture diverse degli stessi `Job` (S5-12):

- **pagato**: `costo_usd` e `costo_tentativi_usd` nel `risultato` dei `Job` pagati nel giorno
  italiano (`pagato_il`, o `creato_il` per quelli che non ce l'hanno) più i `costo_usd` dei
  `chat_message` del giorno;
- **previsto**: la stima per tipo di ogni `Job` `pending` o `running` che chiama un modello,
  qualunque sia il giorno in cui è nato e anche se un tentativo ha già speso;
- **conteggi**: quota demo, pagine e scontrini creati nel giorno, caricamenti negli ultimi 60
  minuti, bozze e preparazioni aperte, domande in chat del giorno.

Le regole stanno in `spesometro_core.guardrail`; qui la lettura e il `log.warning` al primo
rifiuto del giorno per tetto di spesa.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from spesometro_core.enumerazioni import RuoloChat, StatoJob
from spesometro_core.guardrail import (
    COSTO_RIGA_MATCHING_USD,
    FINESTRA_CARICAMENTI,
    FUORI_QUOTA,
    FUSO_DEI_LIMITI,
    STIME_JOB_USD,
    TIPI_CARICAMENTO,
    TIPI_JOB_LLM,
    TIPI_JOB_QUOTA,
    Consumo,
    Limiti,
    Motivo,
    Rifiutato,
    ammissione,
    giorno_italiano,
)
from sqlalchemy import ColumnElement, Numeric, and_, case, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.coda import (
    CHIAVE_COSTO,
    CHIAVE_COSTO_TENTATIVI,
    CHIAVE_PAGATO_IL,
    condizione_da_chiudere,
    istante_pagamento,
)
from spesometro_db.conti import conto_attivo
from spesometro_db.models import ChatMessage, Job

log = logging.getLogger(__name__)

TIPO_ESTRAZIONE_SCONTRINO = "estrazione_scontrino"
TIPO_PREPARAZIONE_VOLANTINO = "preparazione_volantino"
TIPO_PAGINA_VOLANTINO = "estrazione_pagina_volantino"
TIPO_MATCHING_SCONTRINO = "matching_scontrino"

# Nel payload: quante righe abbina un matching, e se il lavoro viene dal catalogo comune (allora
# l'utente non l'ha chiesto e il suo tetto non lo paga, ADR 0039).
CHIAVE_RIGHE = "righe"
CHIAVE_CATALOGO = "catalogo"

# `costo_usd` è una stringa decimale (`str(Decimal)`, anche in notazione scientifica) o un
# numero JSON; un valore mancante o non numerico conta 0, senza far fallire la somma.
_NUMERO = r"^[0-9]*\.?[0-9]+([eE][-+]?[0-9]{1,3})?$"
_ISTANTE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"
_RIGHE = r"^[0-9]{1,4}$"


def _importo(chiave: str) -> ColumnElement[Decimal]:
    testo = Job.risultato[chiave].astext
    return case((testo.regexp_match(_NUMERO), cast(testo, Numeric)), else_=literal(0))


def costo_del_job() -> ColumnElement[Decimal]:
    """L'ultima esecuzione più i tentativi precedenti."""
    return _importo(CHIAVE_COSTO) + _importo(CHIAVE_COSTO_TENTATIVI)


def pagato_tra(inizio: datetime, fine: datetime) -> ColumnElement[bool]:
    """Il `Job` è stato pagato in [inizio, fine). `pagato_il` si confronta come testo, solo se ha
    la forma che scrive la coda: un valore rovinato vale come mancante."""
    testo = Job.risultato[CHIAVE_PAGATO_IL].astext.collate("C")
    return case(
        (
            testo.regexp_match(_ISTANTE),
            and_(testo >= istante_pagamento(inizio), testo < istante_pagamento(fine)),
        ),
        else_=and_(Job.creato_il >= inizio, Job.creato_il < fine),
    )


def _stima_del_job() -> ColumnElement[Decimal]:
    righe = Job.payload[CHIAVE_RIGHE].astext
    per_riga = case(
        (
            and_(Job.tipo == TIPO_MATCHING_SCONTRINO, righe.regexp_match(_RIGHE)),
            cast(righe, Numeric) * COSTO_RIGA_MATCHING_USD,
        ),
        else_=literal(0),
    )
    return case(dict(STIME_JOB_USD), value=Job.tipo, else_=literal(0)) + per_riga


async def spesa_pagata(session: AsyncSession, *, adesso: datetime) -> Decimal:
    """Quanto hanno pagato tutti nel giorno italiano di `adesso`: ciò che guardano l'allarme
    globale, il worker e la sentinella. Mai la stima della coda: con la coda dentro, l'allarme
    non rientrerebbe a mezzanotte."""
    inizio, fine = giorno_italiano(adesso)
    dei_job = await session.scalar(
        select(func.coalesce(func.sum(costo_del_job()), 0)).where(pagato_tra(inizio, fine))
    )
    della_chat = await session.scalar(
        select(func.coalesce(func.sum(ChatMessage.costo_usd), 0)).where(
            ChatMessage.creato_il >= inizio, ChatMessage.creato_il < fine
        )
    )
    return Decimal(dei_job) + Decimal(della_chat)


async def consumo(session: AsyncSession, *, user_id: uuid.UUID, adesso: datetime) -> Consumo:
    """Il consumo dell'utente all'istante `adesso`: il giorno è quello italiano di `adesso`
    (da mezzanotte a mezzanotte, convertito in UTC). Le quote contano i `Job` creati nel giorno,
    la spesa quelli pagati nel giorno; le domande sono i messaggi `utente` dell'utente nel
    giorno. I caricamenti sono i `Job` di estrazione scontrino e di preparazione volantino creati
    dopo `adesso` − 60 minuti. Dice anche se il conto è attivo."""
    inizio, fine = giorno_italiano(adesso)
    costo = costo_del_job()
    suo = Job.user_id == user_id
    a_suo_carico = and_(suo, func.coalesce(Job.payload[CHIAVE_CATALOGO].astext, "") != "true")
    creato_oggi = and_(Job.creato_il >= inizio, Job.creato_il < fine)
    pagato_oggi = pagato_tra(inizio, fine)
    da_pagare = and_(
        Job.stato.in_([StatoJob.PENDING.value, StatoJob.RUNNING.value]),
        Job.tipo.in_(TIPI_JOB_LLM),
    )
    bozza = condizione_da_chiudere(TIPO_ESTRAZIONE_SCONTRINO)
    preparazione = condizione_da_chiudere(TIPO_PREPARAZIONE_VOLANTINO)
    job = (
        await session.execute(
            select(
                func.coalesce(func.sum(costo).filter(pagato_oggi, a_suo_carico), 0),
                func.coalesce(func.sum(costo).filter(pagato_oggi), 0),
                func.coalesce(func.sum(_stima_del_job()).filter(da_pagare, a_suo_carico), 0),
                func.count().filter(suo, creato_oggi, Job.tipo.in_(TIPI_JOB_QUOTA)),
                func.count().filter(suo, creato_oggi, Job.tipo == TIPO_PAGINA_VOLANTINO),
                func.count().filter(suo, creato_oggi, Job.tipo == TIPO_ESTRAZIONE_SCONTRINO),
                func.count().filter(suo, bozza),
                func.count().filter(suo, preparazione),
            ).where(or_(pagato_oggi, and_(suo, or_(creato_oggi, da_pagare, bozza, preparazione))))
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
            select(
                func.count(),
                func.min(Job.creato_il),
                select(conto_attivo(user_id)).scalar_subquery(),
            ).where(
                suo,
                Job.tipo.in_(TIPI_CARICAMENTO),
                Job.creato_il > adesso - FINESTRA_CARICAMENTI,
            )
        )
    ).one()
    return Consumo(
        spesa_utente=Decimal(job[0]) + Decimal(chat[0]),
        spesa_globale=Decimal(job[1]) + Decimal(chat[1]),
        previsto_utente=Decimal(job[2]),
        job_quota_oggi=job[3],
        pagine_oggi=job[4],
        scontrini_oggi=job[5],
        bozze_aperte=job[6],
        preparazioni_aperte=job[7],
        caricamenti_ultima_ora=caricamenti[0],
        primo_caricamento=caricamenti[1],
        domande_oggi=chat[2],
        conto_attivo=caricamenti[2],
    )


@dataclass(frozen=True, slots=True)
class ControlloSpesa:
    """Ciò che serve per controllare i tetti dentro una transazione del database: i limiti in
    vigore e l'istante. Lo passa il web, che tiene i limiti."""

    limiti: Limiti
    adesso: datetime


async def oltre_i_tetti(
    session: AsyncSession, *, user_id: uuid.UUID, controllo: ControlloSpesa
) -> bool:
    """L'utente è al suo tetto o bloccato, o tutti all'allarme: per chi accoda da sé,
    senza un messaggio."""
    letto = await consumo(session, user_id=user_id, adesso=controllo.adesso)
    esito = ammissione(letto, FUORI_QUOTA, demo=False, limiti=controllo.limiti)
    if isinstance(esito, Rifiutato):
        segnala_rifiuto(esito, user_id=user_id, adesso=controllo.adesso)
        return True
    return False


# I tetti di spesa già segnalati nel log oggi (1 processo): il primo rifiuto e basta, per tutti
# gli ingressi (pagine e chat). Tiene solo il giorno corrente: al cambio di giorno si svuota.
_segnalati: set[tuple[Motivo, uuid.UUID | None, date]] = set()


def segnala_rifiuto(rifiuto: Rifiutato, *, user_id: uuid.UUID, adesso: datetime) -> None:
    """`log.warning` al primo rifiuto del giorno per tetto di spesa: tipo di limite, utente e
    spesa, nessun dato degli scontrini né delle domande. L'allarme globale una volta per tutti."""
    if not rifiuto.per_spesa:
        return
    giorno = adesso.astimezone(FUSO_DEI_LIMITI).date()
    chiave = (rifiuto.motivo, None if rifiuto.motivo is Motivo.ALLARME_GLOBALE else user_id, giorno)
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
