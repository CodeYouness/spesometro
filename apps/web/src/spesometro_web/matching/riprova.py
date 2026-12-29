"""Matching in home: righe da abbinare, elementi in revisione e «riprova» per scontrino.

Riga da abbinare (GLOSSARY): `receipt_line.product_id` vuoto e `non_prodotto` falso; ci sono
anche le righe tornate da abbinare dopo un rifiuto in coda di revisione. Gli elementi in
revisione li conta `spesometro_db.revisione.conta_elementi_in_revisione`.

«Riprova» (spec del matching, «Quando gira»): un `Job` `failed` non torna in coda; la riprova
accoda un `Job` `matching_scontrino` nuovo per il `Receipt`, mai un secondo se uno è già
`pending` o `running`. Rieseguire è sicuro: il matching lavora solo sulle righe ancora da
abbinare; prima di accodare passa dai guardrail (ADR 0030). Ogni query filtra per l'utente
della sessione. `matching_in_corso` e
`accoda_matching` sono lo stesso meccanismo per chi accoda il matching di uno scontrino dentro
una sua transazione («È un prodotto», `revisione.messe_da_parte`).

Logica pura, testata in CI: i testi dei contatori, `offri_riprova`, `segnala_fallito`,
`esito_riprova`.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import assert_never

from spesometro_core import Catena, StatoJob
from spesometro_core.guardrail import Rifiutato, messaggio_rifiuto
from spesometro_db.coda import FabbricaSessioni, accoda_in_sessione
from spesometro_db.models import Job, Receipt, ReceiptLine
from spesometro_db.revisione import conta_elementi_in_revisione
from sqlalchemy import ColumnElement, Text, and_, cast, exists, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_web.guardrail import SENZA_QUOTA, verifica_in_sessione
from spesometro_web.matching.esecuzione import CHIAVE_RECEIPT_ID, TIPO_MATCHING, payload_matching
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA


@dataclass(frozen=True, slots=True)
class ScontrinoConRigheDaAbbinare:
    """Uno scontrino dell'utente con righe da abbinare, come lo elenca la home."""

    receipt_id: uuid.UUID
    catena: str
    # Come stampata (senza fuso).
    data_ora: datetime
    righe_da_abbinare: int
    # C'è un `Job` di matching `pending` o `running` per questo `Receipt`.
    matching_in_corso: bool
    # L'ultimo `Job` di matching di questo `Receipt` è `failed`.
    ultimo_matching_fallito: bool


@dataclass(frozen=True, slots=True)
class StatoMatchingHome:
    """Ciò che la home mostra del matching: i due contatori e gli scontrini da completare."""

    elementi_in_revisione: int
    # Dal più recente.
    scontrini: tuple[ScontrinoConRigheDaAbbinare, ...] = ()

    @property
    def righe_da_abbinare(self) -> int:
        return sum(s.righe_da_abbinare for s in self.scontrini)


class EsitoRiprova(StrEnum):
    ACCODATO = "accodato"
    GIA_IN_CORSO = "gia_in_corso"
    NIENTE_DA_ABBINARE = "niente_da_abbinare"
    # `Receipt` inesistente o di un altro utente: indistinguibili per chi chiama.
    NON_TROVATO = "non_trovato"


# Le righe restano da abbinare per un guasto dell'app: non è un lavoro da fare a mano.
TESTO_MATCHING_FALLITO = (
    "L'abbinamento automatico non è riuscito. Non devi abbinare le righe a mano: premi «Riprova»."
)

# Lo stato del matching di un utente: ciò che la home riceve da `mount_ui`.
type LetturaMatchingHome = Callable[[uuid.UUID], Awaitable[StatoMatchingHome]]
# «Riprova» `(user_id, receipt_id)`: `user_id` sempre quello della sessione. `Rifiutato`: oltre
# un limite dei guardrail, nulla accodato.
type FunzioneRiprova = Callable[[uuid.UUID, uuid.UUID], Awaitable[EsitoRiprova | Rifiutato]]


def testo_righe_da_abbinare(numero: int) -> str:
    if numero == 0:
        return "Nessuna riga da abbinare"
    return f"{numero} {'riga' if numero == 1 else 'righe'} da abbinare"


def testo_elementi_in_revisione(numero: int) -> str:
    if numero == 0:
        return "Nessun elemento in revisione"
    return f"{numero} {'elemento' if numero == 1 else 'elementi'} in revisione"


def testo_scontrino(scontrino: ScontrinoConRigheDaAbbinare) -> str:
    """Catena, data e ora come stampate, righe da abbinare: nessun testo delle righe."""
    quando = scontrino.data_ora.strftime("%d/%m/%Y %H:%M")
    righe = testo_righe_da_abbinare(scontrino.righe_da_abbinare)
    return f"{NOMI_CATENA[Catena(scontrino.catena)]}, {quando}: {righe}"


def offri_riprova(scontrino: ScontrinoConRigheDaAbbinare) -> bool:
    """Il pulsante «riprova» c'è se restano righe da abbinare e nessun matching è in corso."""
    return scontrino.righe_da_abbinare > 0 and not scontrino.matching_in_corso


def segnala_fallito(scontrino: ScontrinoConRigheDaAbbinare) -> bool:
    """La home dice che l'abbinamento non è riuscito solo dove offre anche «riprova»: mai con
    un nuovo matching in corso."""
    return offri_riprova(scontrino) and scontrino.ultimo_matching_fallito


def esito_riprova(
    *, trovato: bool, matching_in_corso: bool, righe_da_abbinare: int
) -> EsitoRiprova:
    """Cosa fa «riprova»: accoda un `Job` nuovo solo per uno scontrino dell'utente con righe da
    abbinare e senza un `Job` di matching già `pending` o `running`."""
    if not trovato:
        return EsitoRiprova.NON_TROVATO
    if matching_in_corso:
        return EsitoRiprova.GIA_IN_CORSO
    if righe_da_abbinare == 0:
        return EsitoRiprova.NIENTE_DA_ABBINARE
    return EsitoRiprova.ACCODATO


def messaggio_riprova(esito: EsitoRiprova | Rifiutato) -> str:
    if isinstance(esito, Rifiutato):
        return messaggio_rifiuto(esito)
    match esito:
        case EsitoRiprova.ACCODATO:
            return "Abbinamento rimesso in coda."
        case EsitoRiprova.GIA_IN_CORSO:
            return "Abbinamento già in corso."
        case EsitoRiprova.NIENTE_DA_ABBINARE:
            return "Nessuna riga da abbinare."
        case EsitoRiprova.NON_TROVATO:
            return "Scontrino non trovato."
        case _:
            assert_never(esito)


def _riga_da_abbinare(user_id: uuid.UUID) -> ColumnElement[bool]:
    return and_(
        ReceiptLine.user_id == user_id,
        ReceiptLine.product_id.is_(None),
        ReceiptLine.non_prodotto.is_(False),
    )


def _matching_in_corso(user_id: uuid.UUID, receipt_id: ColumnElement[str]) -> ColumnElement[bool]:
    """Esiste un `Job` di matching `pending` o `running` dell'utente per quel `Receipt`."""
    return exists().where(
        Job.user_id == user_id,
        Job.tipo == TIPO_MATCHING,
        Job.stato.in_([StatoJob.PENDING.value, StatoJob.RUNNING.value]),
        Job.payload[CHIAVE_RECEIPT_ID].astext == receipt_id,
    )


def _ultimo_matching_fallito(
    user_id: uuid.UUID, receipt_id: ColumnElement[str]
) -> ColumnElement[bool]:
    """Il `Job` di matching più recente dell'utente per quel `Receipt` è `failed`; falso se non
    ce n'è nessuno. I `failed` seguiti da un `Job` riuscito non contano."""
    ultimo_stato = (
        select(Job.stato)
        .where(
            Job.user_id == user_id,
            Job.tipo == TIPO_MATCHING,
            Job.payload[CHIAVE_RECEIPT_ID].astext == receipt_id,
        )
        .order_by(Job.creato_il.desc(), Job.id)
        .limit(1)
        .scalar_subquery()
    )
    return func.coalesce(ultimo_stato == StatoJob.FAILED.value, False)


async def stato_matching_home(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID
) -> StatoMatchingHome:
    """Elementi in revisione e scontrini con righe da abbinare dell'utente `user_id`."""
    async with session_factory() as session:
        righe = (
            await session.execute(
                select(
                    Receipt.id,
                    Receipt.catena,
                    Receipt.data_ora,
                    func.count(ReceiptLine.id).label("righe"),
                    _matching_in_corso(user_id, cast(Receipt.id, Text)).label("in_corso"),
                    _ultimo_matching_fallito(user_id, cast(Receipt.id, Text)).label("fallito"),
                )
                .join(ReceiptLine, ReceiptLine.receipt_id == Receipt.id)
                .where(Receipt.user_id == user_id, _riga_da_abbinare(user_id))
                .group_by(Receipt.id)
                .order_by(Receipt.data_ora.desc(), Receipt.id)
            )
        ).all()
        elementi = await conta_elementi_in_revisione(session, user_id=user_id)
    return StatoMatchingHome(
        elementi_in_revisione=elementi,
        scontrini=tuple(
            ScontrinoConRigheDaAbbinare(
                receipt_id=r.id,
                catena=r.catena,
                data_ora=r.data_ora,
                righe_da_abbinare=r.righe,
                matching_in_corso=r.in_corso,
                ultimo_matching_fallito=r.fallito,
            )
            for r in righe
        ),
    )


async def matching_in_corso(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> bool:
    """C'è un `Job` di matching `pending` o `running` dell'utente per il `Receipt`. Chi chiama
    tiene il `Receipt` bloccato (`FOR UPDATE`) fino al commit: due azioni concorrenti sullo
    stesso scontrino non vedono entrambe «nessun matching» e non accodano due `Job`."""
    return bool(
        await session.scalar(select(_matching_in_corso(user_id, literal(str(receipt_id), Text))))
    )


async def ultimo_matching_fallito(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> bool:
    """L'ultimo `Job` di matching dell'utente per il `Receipt` è `failed`, come in home."""
    return bool(
        await session.scalar(
            select(_ultimo_matching_fallito(user_id, literal(str(receipt_id), Text)))
        )
    )


async def righe_da_abbinare(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(ReceiptLine)
            .where(ReceiptLine.receipt_id == receipt_id, _riga_da_abbinare(user_id))
        )
        or 0
    )


async def accoda_matching(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> uuid.UUID:
    """Un `Job` di matching per il `Receipt`, nella transazione di chi chiama: esiste solo se
    quella va a buon fine."""
    righe = await righe_da_abbinare(session, user_id=user_id, receipt_id=receipt_id)
    return await accoda_in_sessione(
        session, user_id=user_id, tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, righe)
    )


def lettura_matching_home(session_factory: FabbricaSessioni) -> LetturaMatchingHome:
    """La lettura vera dei contatori della home, legata alla session factory dell'app."""

    async def leggi(user_id: uuid.UUID) -> StatoMatchingHome:
        return await stato_matching_home(session_factory, user_id=user_id)

    return leggi


async def riprova_matching(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
    adesso: datetime | None = None,
) -> EsitoRiprova | Rifiutato:
    """Accoda un `Job` di matching nuovo per il `Receipt` `receipt_id` dell'utente `user_id`,
    se `esito_riprova` lo consente e i guardrail lo ammettono all'istante `adesso` (di default
    adesso); altrimenti il rifiuto, nulla accodato. Il `Receipt` resta bloccato fino al commit:
    due «riprova» concorrenti sullo stesso scontrino non accodano due `Job`."""
    async with session_factory() as session, session.begin():
        trovato = (
            await session.scalar(
                select(Receipt.id)
                .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
                .with_for_update()
            )
        ) is not None
        in_corso = trovato and await matching_in_corso(
            session, user_id=user_id, receipt_id=receipt_id
        )
        righe = (
            await righe_da_abbinare(session, user_id=user_id, receipt_id=receipt_id)
            if trovato
            else 0
        )
        esito = esito_riprova(trovato=trovato, matching_in_corso=in_corso, righe_da_abbinare=righe)
        if esito is EsitoRiprova.ACCODATO:
            rifiutato = await verifica_in_sessione(
                session, user_id=user_id, richiesta=SENZA_QUOTA, adesso=adesso or orologio_utc()
            )
            if rifiutato is not None:
                return rifiutato
            await accoda_matching(session, user_id=user_id, receipt_id=receipt_id)
    return esito


def funzione_riprova(
    session_factory: FabbricaSessioni, orologio: Orologio = orologio_utc
) -> FunzioneRiprova:
    """«Riprova» vera, legata alla session factory e all'orologio dell'app:
    `(user_id, receipt_id)`."""

    async def riprova(user_id: uuid.UUID, receipt_id: uuid.UUID) -> EsitoRiprova | Rifiutato:
        return await riprova_matching(
            session_factory, user_id=user_id, receipt_id=receipt_id, adesso=orologio()
        )

    return riprova
