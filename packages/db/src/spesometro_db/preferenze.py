"""Salvataggio delle preferenze della lista ottimizzata (ADR 0026; spec `lista-ottimizzata`,
ticket 07).

La lettura è `spesometro_db.lista.leggi_preferenze`. Qui il salvataggio dei campi di `User` e
le esclusioni (aggiungi e togli), sempre filtrati per `user_id`. La validazione dei valori sta
nella pagina; i vincoli del database restano l'ultima difesa.
"""

import uuid

from spesometro_core import Attributo, TipoEsclusione
from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.lista import Preferenze
from spesometro_db.models import Exclusion, User


async def salva_preferenze(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, preferenze: Preferenze
) -> bool:
    """Scrive le preferenze dell'utente (le esclusioni no: hanno le loro funzioni). `False` se il
    conto non c'è più: il profilo lo crea solo `spesometro_db.profilo`."""
    valori = {
        "catena_abituale": (
            None if preferenze.catena_abituale is None else preferenze.catena_abituale.value
        ),
        "carte_fedelta": [c.value for c in preferenze.carte_fedelta],
        "risparmio_minimo_per_negozio": preferenze.risparmio_minimo_per_negozio,
        "max_negozi": preferenze.max_negozi,
        "scorta_sconto_minimo": preferenze.scorta_sconto_minimo,
        "scorta_budget": preferenze.scorta_budget,
    }
    async with session_factory() as session, session.begin():
        scritto = await session.scalar(
            update(User).where(User.id == user_id).values(**valori).returning(User.id)
        )
    return scritto is not None


async def aggiungi_esclusione(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    attributo: Attributo,
    tipo: TipoEsclusione,
) -> None:
    """Aggiunge l'esclusione; se l'attributo è già escluso ne cambia il tipo."""
    async with session_factory() as session, session.begin():
        await session.execute(
            insert(Exclusion)
            .values(user_id=user_id, attributo=attributo.value, tipo=tipo.value)
            .on_conflict_do_update(
                index_elements=[Exclusion.user_id, Exclusion.attributo],
                set_={"tipo": tipo.value},
            )
        )


async def togli_esclusione(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, attributo: Attributo
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(Exclusion).where(
                Exclusion.user_id == user_id, Exclusion.attributo == attributo.value
            )
        )
