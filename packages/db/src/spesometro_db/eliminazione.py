"""Bloccare, sbloccare ed eliminare un conto: la parte sul database (S5-16, ADR 0046).

La riga `app_user` porta lo stato (`bloccato_il`, `eliminazione_chiesta_il`) ed è l'ultima a
sparire: un'eliminazione interrotta si riprende da qui. L'ordine dei passi, con lo Storage e
Supabase Auth, sta in `spesometro_web.conto`.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from spesometro_core import StatoJob
from sqlalchemy import Table, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.base import Base
from spesometro_db.models import Job, McpCollegamento, Receipt, SessioneAccesso, ShoppingList, User

type FabbricaSessioni = async_sessionmaker[AsyncSession]

# Tabelle del checkpointer LangGraph (migrazione 0006): `thread_id` è l'id della `shopping_list`
# come testo, senza chiave esterna, quindi il cascade non le raggiunge.
TABELLE_DEL_CHECKPOINTER = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
# L'errore dei `Job` chiusi dal blocco: non è un guasto, e la sentinella non lo segnala.
ERRORE_CONTO_BLOCCATO = "conto bloccato"


@dataclass(frozen=True, slots=True)
class StatoConto:
    bloccato_il: datetime | None
    eliminazione_chiesta_il: datetime | None


@dataclass(frozen=True, slots=True)
class DatiDelConto:
    """Quanto c'è sul database: conteggi e una data, nessun contenuto."""

    righe: dict[str, int]  # tabella -> righe, solo quelle non vuote
    checkpoint: int
    ultimo_scontrino: datetime | None

    @property
    def vuoto(self) -> bool:
        return not self.righe and not self.checkpoint


async def stato_del_conto(
    session_factory: FabbricaSessioni, user_id: uuid.UUID
) -> StatoConto | None:
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(User.bloccato_il, User.eliminazione_chiesta_il).where(User.id == user_id)
            )
        ).one_or_none()
    return None if riga is None else StatoConto(riga.bloccato_il, riga.eliminazione_chiesta_il)


async def blocca(
    session_factory: FabbricaSessioni,
    user_id: uuid.UUID,
    *,
    adesso: datetime,
    per_eliminare: bool = False,
) -> bool:
    """Il conto non entra più: via sessioni e collegamenti, chiusi i lavori in coda. `False` se
    non esiste. Un conto già bloccato tiene la data di prima; `per_eliminare` segna anche che
    l'eliminazione è cominciata."""
    valori = {"bloccato_il": func.coalesce(User.bloccato_il, adesso)}
    if per_eliminare:
        valori["eliminazione_chiesta_il"] = func.coalesce(User.eliminazione_chiesta_il, adesso)
    async with session_factory() as session, session.begin():
        trovato = await session.scalar(
            update(User).where(User.id == user_id).values(**valori).returning(User.id)
        )
        if trovato is None:
            return False
        await session.execute(delete(SessioneAccesso).where(SessioneAccesso.user_id == user_id))
        await session.execute(delete(McpCollegamento).where(McpCollegamento.user_id == user_id))
        await session.execute(
            update(Job)
            .where(Job.user_id == user_id, Job.stato == StatoJob.PENDING.value)
            .values(stato=StatoJob.FAILED.value, errore=ERRORE_CONTO_BLOCCATO, lease_scade_il=None)
        )
    return True


async def sblocca(session_factory: FabbricaSessioni, user_id: uuid.UUID) -> bool:
    """`False` se il conto non esiste, non è bloccato o la sua eliminazione è già cominciata."""
    async with session_factory() as session, session.begin():
        sbloccato = await session.scalar(
            update(User)
            .where(
                User.id == user_id,
                User.bloccato_il.is_not(None),
                User.eliminazione_chiesta_il.is_(None),
            )
            .values(bloccato_il=None)
            .returning(User.id)
        )
    return sbloccato is not None


async def lavori_in_corso(session_factory: FabbricaSessioni, user_id: uuid.UUID) -> int:
    async with session_factory() as session:
        return (
            await session.scalar(
                select(func.count())
                .select_from(Job)
                .where(Job.user_id == user_id, Job.stato == StatoJob.RUNNING.value)
            )
            or 0
        )


async def dati_del_conto(session_factory: FabbricaSessioni, user_id: uuid.UUID) -> DatiDelConto:
    """Le righe del conto in ogni tabella con `user_id`, lette dai metadati: una tabella nuova
    entra da sola."""
    async with session_factory() as session:
        righe = {}
        for tabella in tabelle_con_utente():
            quante = await session.scalar(
                select(func.count()).select_from(tabella).where(tabella.c.user_id == user_id)
            )
            if quante:
                righe[tabella.name] = quante
        thread_ids = await _thread_ids(session, user_id)
        checkpoint = 0
        for nome in TABELLE_DEL_CHECKPOINTER:
            checkpoint += await session.scalar(
                text(f"SELECT count(*) FROM {nome} WHERE thread_id = ANY(:ids)"),
                {"ids": thread_ids},
            )
        ultimo = await session.scalar(
            select(func.max(Receipt.data_ora)).where(Receipt.user_id == user_id)
        )
    return DatiDelConto(righe=righe, checkpoint=checkpoint, ultimo_scontrino=ultimo)


def tabelle_con_utente() -> list[Table]:
    return [t for t in Base.metadata.sorted_tables if "user_id" in t.c]


async def _thread_ids(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    liste = await session.scalars(select(ShoppingList.id).where(ShoppingList.user_id == user_id))
    return [str(i) for i in liste]


async def cancella_conto_in_sessione(session: AsyncSession, user_id: uuid.UUID) -> None:
    """I checkpoint delle sue liste e la riga `app_user`: il `ON DELETE CASCADE` toglie tutto il
    resto (ADR 0014 punto 15)."""
    if thread_ids := await _thread_ids(session, user_id):
        for tabella in TABELLE_DEL_CHECKPOINTER:
            await session.execute(
                text(f"DELETE FROM {tabella} WHERE thread_id = ANY(:ids)"), {"ids": thread_ids}
            )
    await session.execute(delete(User).where(User.id == user_id))


async def cancella_conto(session_factory: FabbricaSessioni, user_id: uuid.UUID) -> None:
    async with session_factory() as session, session.begin():
        await cancella_conto_in_sessione(session, user_id)


_SENZA_LISTA = "NOT EXISTS (SELECT 1 FROM shopping_list s WHERE s.id::text = c.thread_id)"


async def conta_checkpoint_orfani(session_factory: FabbricaSessioni) -> int:
    quanti = 0
    async with session_factory() as session:
        for tabella in TABELLE_DEL_CHECKPOINTER:
            quanti += await session.scalar(
                text(f"SELECT count(*) FROM {tabella} c WHERE {_SENZA_LISTA}")
            )
    return quanti


async def cancella_checkpoint_orfani(session_factory: FabbricaSessioni) -> int:
    """I checkpoint di liste che non esistono più, di chiunque fossero: li lascia un grafo che
    finiva mentre il conto spariva. La riga della lista nasce prima del grafo, quindi una
    proposta in corso non è mai orfana."""
    tolti = 0
    async with session_factory() as session, session.begin():
        for tabella in TABELLE_DEL_CHECKPOINTER:
            esito = await session.execute(text(f"DELETE FROM {tabella} c WHERE {_SENZA_LISTA}"))
            tolti += esito.rowcount
    return tolti
