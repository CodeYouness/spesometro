"""Catalogo comune dei volantini (ADR 0039, precisa ADR 0036): dall'account che li raccoglie agli
altri. Spento di default: si accende solo col via libera descritto nell'ADR.

Una consegna copia il volantino e le sue offerte nell'account dell'utente, come il riuso di ADR
0036, e accoda il suo `matching_volantino`, segnato nel payload: il suo costo non consuma il tetto
di chi riceve. `CatalogoConsegna` ricorda i file già consegnati: un
volantino eliminato dall'utente non rinasce, e il ritiro sa quali copie togliere.

Ritiro da comando, se una catena lo chiede:

    uv run --env-file .env python -m spesometro_db.catalogo_comune ritira <sha256>
    uv run --env-file .env python -m spesometro_db.catalogo_comune ritira-catena <catena>
"""

import asyncio
import logging
import os
import sys
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date

from spesometro_core import Catena
from sqlalchemy import exists, insert, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as insert_pg

from spesometro_db.coda import FabbricaSessioni, accoda_in_sessione
from spesometro_db.engine import create_engine, create_session_factory
from spesometro_db.guardrail import CHIAVE_CATALOGO
from spesometro_db.models import CatalogoConsegna, Flyer, Offer, User
from spesometro_db.volantini import (
    CHIAVE_FLYER_ID,
    TIPO_MATCHING_VOLANTINO,
    copia_offerte,
    elimina_volantino,
    pagina_non_letta,
    volantino_con_impronta,
)

log = logging.getLogger(__name__)

# Le colonne della testata che passano nella copia.
COLONNE_TESTATA = (
    "catena",
    "insegna",
    "zona",
    "validita_da",
    "validita_a",
    "tipo",
    "numero_pagine",
    "url_origine",
    "sha256",
)


@dataclass(frozen=True, slots=True)
class DaConsegnare:
    user_id: uuid.UUID
    flyer_id: uuid.UUID
    sha256: str


async def da_consegnare(
    session_factory: FabbricaSessioni,
    *,
    catalogo_user_id: uuid.UUID,
    esclusi: Collection[uuid.UUID],
    oggi: date,
) -> list[DaConsegnare]:
    """Le prossime consegne, al più una per utente: volantini del catalogo inclusi, letti per
    intero e non scaduti, che l'utente non ha ancora ricevuto. Prima quello che scade prima."""
    consegnato = exists().where(
        CatalogoConsegna.user_id == User.id, CatalogoConsegna.sha256 == Flyer.sha256
    )
    con_offerte = exists().where(Offer.user_id == Flyer.user_id, Offer.flyer_id == Flyer.id)
    async with session_factory() as session:
        righe = await session.execute(
            select(User.id, Flyer.id, Flyer.sha256)
            .ext(distinct_on(User.id))
            .select_from(Flyer)
            .join(User, User.id != Flyer.user_id)
            .where(
                Flyer.user_id == catalogo_user_id,
                User.id.not_in(list(esclusi)),
                User.bloccato_il.is_(None),
                Flyer.incluso.is_(True),
                Flyer.validita_a >= oggi,
                con_offerte,
                ~exists(pagina_non_letta()),
                ~consegnato,
            )
            .order_by(User.id, Flyer.validita_a, Flyer.id)
        )
        return [DaConsegnare(*r) for r in righe]


async def consegna(
    session_factory: FabbricaSessioni, *, catalogo_user_id: uuid.UUID, voce: DaConsegnare
) -> bool:
    """Una consegna in una transazione; `True` se ha copiato il volantino. Chi ha già lo stesso
    file per conto suo riceve solo la riga, senza `flyer_id`: il ritiro non lo tocca."""
    async with session_factory() as session, session.begin():
        origine = await session.scalar(
            select(Flyer)
            .where(Flyer.id == voce.flyer_id, Flyer.user_id == catalogo_user_id)
            .with_for_update(read=True)
        )
        if origine is None:
            return False
        nuova = await session.scalar(
            insert_pg(CatalogoConsegna)
            .values(user_id=voce.user_id, sha256=voce.sha256)
            .on_conflict_do_nothing()
            .returning(CatalogoConsegna.sha256)
        )
        if nuova is None:
            return False
        suo = await volantino_con_impronta(session, user_id=voce.user_id, impronta=voce.sha256)
        if suo is not None:
            return False
        flyer_id = uuid.uuid4()
        valori = {c: getattr(origine, c) for c in COLONNE_TESTATA}
        await session.execute(
            insert(Flyer).values(id=flyer_id, user_id=voce.user_id, incluso=True, **valori)
        )
        await copia_offerte(
            session,
            donatore=(catalogo_user_id, voce.flyer_id),
            user_id=voce.user_id,
            flyer_id=flyer_id,
        )
        riga = await session.get(CatalogoConsegna, (voce.user_id, voce.sha256))
        assert riga is not None
        riga.flyer_id = flyer_id
        await accoda_in_sessione(
            session,
            user_id=voce.user_id,
            tipo=TIPO_MATCHING_VOLANTINO,
            payload={CHIAVE_FLYER_ID: str(flyer_id), CHIAVE_CATALOGO: True},
        )
    return True


async def ritira(
    session_factory: FabbricaSessioni, *, catalogo_user_id: uuid.UUID, sha256: str
) -> int:
    """Toglie un volantino dal catalogo e tutte le copie consegnate; restituisce quante copie.
    Prima l'originale, così nessuna passata lo riconsegna nel frattempo. I volantini che gli
    utenti hanno caricato da soli restano."""
    async with session_factory() as session:
        originale = await volantino_con_impronta(session, user_id=catalogo_user_id, impronta=sha256)
    if originale is not None:
        rimasti = await elimina_volantino(
            session_factory, user_id=catalogo_user_id, flyer_id=originale.id
        )
        if rimasti:
            # Di norma le pagine sono già eliminate dopo la lettura; qui il bucket non c'è.
            log.warning("Pagine da togliere dal bucket, se ci sono ancora: %s", rimasti)
    async with session_factory() as session:
        copie = (
            await session.execute(
                select(CatalogoConsegna.user_id, CatalogoConsegna.flyer_id).where(
                    CatalogoConsegna.sha256 == sha256, CatalogoConsegna.flyer_id.is_not(None)
                )
            )
        ).all()
    for user_id, flyer_id in copie:
        await elimina_volantino(session_factory, user_id=user_id, flyer_id=flyer_id)
    return len(copie)


async def ritira_catena(
    session_factory: FabbricaSessioni, *, catalogo_user_id: uuid.UUID, catena: Catena
) -> int:
    """Come `ritira`, per tutti i volantini di una catena: quelli ancora nel catalogo e quelli
    già tolti da lì ma rimasti nelle copie."""
    async with session_factory() as session:
        impronte = set(
            await session.scalars(
                select(Flyer.sha256).where(
                    Flyer.catena == catena.value,
                    (Flyer.user_id == catalogo_user_id)
                    | exists().where(CatalogoConsegna.flyer_id == Flyer.id),
                )
            )
        )
    totale = 0
    for sha256 in sorted(impronte):
        totale += await ritira(session_factory, catalogo_user_id=catalogo_user_id, sha256=sha256)
    return totale


async def _comando(azione: str, valore: str) -> int:
    engine = create_engine(os.environ["DATABASE_URL"], pool_size=1)
    fabbrica = create_session_factory(engine)
    catalogo = uuid.UUID(os.environ["CATALOGO_USER_ID"])
    try:
        if azione == "ritira-catena":
            return await ritira_catena(fabbrica, catalogo_user_id=catalogo, catena=Catena(valore))
        return await ritira(fabbrica, catalogo_user_id=catalogo, sha256=valore)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("ritira", "ritira-catena"):
        sys.exit("Uso: python -m spesometro_db.catalogo_comune ritira <sha256> | ritira-catena <c>")
    print(f"Copie eliminate: {asyncio.run(_comando(sys.argv[1], sys.argv[2]))}")
