"""Le sessioni aperte su Postgres (ADR 0042): sopravvivono al container che le ha create.

L'id di sessione sta nel cookie firmato del browser; qui se ne salva solo l'impronta.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.conti import conto_attivo
from spesometro_db.models import SessioneAccesso


@dataclass(frozen=True, slots=True)
class SessioneAperta:
    user_id: uuid.UUID
    email: str
    login_at: datetime


def impronta(id_sessione: str) -> str:
    return hashlib.sha256(id_sessione.encode()).hexdigest()


async def salva_sessione(
    session_factory: FabbricaSessioni, id_sessione: str, aperta: SessioneAperta
) -> None:
    """Scrive la sessione; un nuovo login dallo stesso browser sostituisce quella di prima."""
    valori = {"user_id": aperta.user_id, "email": aperta.email, "login_at": aperta.login_at}
    async with session_factory() as session, session.begin():
        await session.execute(
            insert(SessioneAccesso)
            .values(impronta=impronta(id_sessione), **valori)
            .on_conflict_do_update(index_elements=[SessioneAccesso.impronta], set_=valori)
        )


async def leggi_sessione(
    session_factory: FabbricaSessioni, id_sessione: str, *, login_dopo: datetime
) -> SessioneAperta | None:
    """La sessione con quell'id, se il login è successivo a `login_dopo` e il conto è attivo.
    L'unica lettura: ricrea la sessione dopo un deploy e la ricontrolla mentre è in uso."""
    async with session_factory() as session:
        riga = await session.scalar(
            select(SessioneAccesso).where(
                SessioneAccesso.impronta == impronta(id_sessione),
                SessioneAccesso.login_at > login_dopo,
                conto_attivo(SessioneAccesso.user_id),
            )
        )
    return None if riga is None else SessioneAperta(riga.user_id, riga.email, riga.login_at)


async def elimina_sessione(session_factory: FabbricaSessioni, id_sessione: str) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(SessioneAccesso).where(SessioneAccesso.impronta == impronta(id_sessione))
        )


async def pulisci_sessioni(session_factory: FabbricaSessioni, *, login_fino_a: datetime) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(SessioneAccesso).where(SessioneAccesso.login_at <= login_fino_a)
        )
