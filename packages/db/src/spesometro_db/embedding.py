"""Embedding delle offerte per la ricerca della chat (ADR 0031): letture, scrittura, `Job`.

Le offerte senza embedding si incorporano in tre momenti: nel `Job` `matching_volantino` dopo
l'abbinamento (quelle del volantino), nel `Job` `embedding_offerte` accodato dal ricalcolo
notturno (le offerte valide ancora senza: volantini esistenti, demo seminata, errori precedenti)
e dal comando una tantum:

    uv run python -m spesometro_db.embedding

che accoda subito lo stesso `Job` per ogni utente che ne ha bisogno (connessione da
`DATABASE_URL`, session pooler 5432: ADR 0001). Lo esegue il worker dell'app.

I vettori vivono finché l'offerta non scade (`non_scaduta`, S5-17): `pulizie.py` li azzera
nella passata oraria e qui non si rimettono.

Il vettore si scrive solo se l'offerta è ancora senza: una riesecuzione non ripaga nulla di già
scritto. Il costo lo somma chi chiama nel `risultato` del suo `Job`.
"""

import asyncio
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from spesometro_core import StatoJob
from spesometro_core.chat import da_incorporare
from spesometro_core.provider.chat import Incorporatore
from spesometro_core.provider.listino import costo_usd
from spesometro_core.scontrino import oggi_in_italia
from sqlalchemy import ColumnElement, exists, func, insert, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.coda import FabbricaSessioni, accoda_in_sessione
from spesometro_db.models import Job, Offer, ProductGroup, User

TIPO_EMBEDDING_OFFERTE = "embedding_offerte"
# Un `Job` di embedding ancora da fare o in corso: un altro non aggiungerebbe nulla.
_STATI_APERTI = (StatoJob.PENDING.value, StatoJob.RUNNING.value)


@dataclass(frozen=True, slots=True)
class OffertaDaIncorporare:
    id: uuid.UUID
    testo: str


def _valida_il(giorno: date) -> Any:
    return (Offer.validita_da <= giorno) & (Offer.validita_a >= giorno)


def non_scaduta(oggi: date) -> ColumnElement[bool]:
    """Le sole offerte che tengono l'embedding, e che la chat cerca per significato: in corso,
    future o senza data di fine. Una regola sola per chi scrive, chi legge e chi pulisce."""
    return or_(Offer.validita_a.is_(None), Offer.validita_a >= oggi)


async def offerte_senza_embedding(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    oggi: date,
    flyer_id: uuid.UUID | None = None,
) -> list[OffertaDaIncorporare]:
    """Le offerte dell'utente senza embedding, col testo da incorporare: quelle non scadute del
    `Flyer` `flyer_id`, o senza `flyer_id` tutte quelle valide `oggi`."""
    condizioni = [Offer.user_id == user_id, Offer.embedding.is_(None)]
    if flyer_id is not None:
        condizioni += [Offer.flyer_id == flyer_id, non_scaduta(oggi)]
    else:
        condizioni.append(_valida_il(oggi))
    righe = await session.execute(
        select(Offer.id, Offer.testo_grezzo, Offer.marca, ProductGroup.nome)
        .outerjoin(
            ProductGroup,
            (ProductGroup.user_id == Offer.user_id) & (ProductGroup.id == Offer.group_id),
        )
        .where(*condizioni)
        .order_by(Offer.id)
    )
    return [
        OffertaDaIncorporare(
            r.id, da_incorporare(r.testo_grezzo, marca=r.marca, nome_gruppo=r.nome)
        )
        for r in righe
    ]


@dataclass(slots=True)
class EsitoEmbedding:
    offerte: int = 0  # incorporate e scritte
    token: int = 0
    modello: str | None = None
    costo_usd: Decimal = Decimal(0)


async def incorpora_offerte(
    session_factory: FabbricaSessioni,
    incorporatore: Incorporatore,
    *,
    user_id: uuid.UUID,
    oggi: date,
    flyer_id: uuid.UUID | None = None,
) -> EsitoEmbedding:
    """Incorpora le offerte senza embedding (vedi `offerte_senza_embedding`) e scrive i
    vettori. Nessuna chiamata se non ce n'è. La chiamata al servizio sta fuori da ogni
    transazione; gli errori salgono a chi chiama."""
    esito = EsitoEmbedding()
    async with session_factory() as session:
        offerte = await offerte_senza_embedding(
            session, user_id=user_id, oggi=oggi, flyer_id=flyer_id
        )
    if not offerte:
        return esito
    incorporamento = await incorporatore.incorpora([o.testo for o in offerte])
    esito.token = incorporamento.token
    esito.modello = incorporamento.modello
    esito.costo_usd = costo_usd(incorporamento.modello, incorporamento.token, 0)
    async with session_factory() as session, session.begin():
        for offerta, vettore in zip(offerte, incorporamento.vettori, strict=True):
            scritta = await session.scalar(
                update(Offer)
                .where(
                    Offer.id == offerta.id,
                    Offer.user_id == user_id,
                    Offer.embedding.is_(None),
                )
                .values(embedding=list(vettore))
                .returning(Offer.id)
            )
            esito.offerte += scritta is not None
    return esito


async def accoda_embedding(session: AsyncSession, *, user_id: uuid.UUID) -> uuid.UUID:
    """Un `Job` `embedding_offerte` dell'utente nella transazione di chi chiama, o l'id di
    quello già `pending` o `running`."""
    esistente = await session.scalar(
        select(Job.id)
        .where(
            Job.user_id == user_id,
            Job.tipo == TIPO_EMBEDDING_OFFERTE,
            Job.stato.in_(_STATI_APERTI),
        )
        .order_by(Job.creato_il, Job.id)
        .limit(1)
    )
    if esistente is not None:
        return esistente
    return await accoda_in_sessione(
        session, user_id=user_id, tipo=TIPO_EMBEDDING_OFFERTE, payload=None
    )


async def accoda_embedding_mancanti(session: AsyncSession, *, giorno: date) -> int:
    """Un `Job` `embedding_offerte` per ogni utente non bloccato con offerte valide `giorno`
    senza embedding e senza un `Job` di embedding aperto, in un solo `INSERT ... SELECT`,
    nella transazione di chi chiama. Restituisce quanti ne ha accodati: zero se non serve."""
    serve = exists().where(Offer.user_id == User.id, Offer.embedding.is_(None), _valida_il(giorno))
    aperto = exists().where(
        Job.user_id == User.id,
        Job.tipo == TIPO_EMBEDDING_OFFERTE,
        Job.stato.in_(_STATI_APERTI),
    )
    accodati = await session.scalars(
        insert(Job)
        .from_select(
            ["id", "user_id", "tipo"],
            select(func.gen_random_uuid(), User.id, literal(TIPO_EMBEDDING_OFFERTE)).where(
                serve, ~aperto, User.bloccato_il.is_(None)
            ),
            include_defaults=False,
        )
        .returning(Job.id)
    )
    return len(accodati.all())


async def _accoda_subito() -> int:
    from spesometro_db.engine import create_engine, create_session_factory

    engine = create_engine(pool_size=1)
    try:
        async with create_session_factory(engine)() as session, session.begin():
            return await accoda_embedding_mancanti(session, giorno=oggi_in_italia())
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m spesometro_db.embedding`: accoda subito i `Job` di embedding che servono."""
    if argv:
        print("Uso: python -m spesometro_db.embedding (nessun argomento)", file=sys.stderr)
        return 2
    accodati = asyncio.run(_accoda_subito())
    print(f"Job {TIPO_EMBEDDING_OFFERTE} accodati: {accodati}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
