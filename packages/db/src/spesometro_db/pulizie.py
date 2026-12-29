"""Pulizie del database che si possono sempre rifare (S5-17): qui non si cancella nessuna riga.

Girano nella passata oraria del worker, a blocchi: una transazione per blocco, pochi blocchi per
passata; un arretrato si smaltisce nelle ore dopo. Una passata interrotta da un deploy annulla
solo il blocco in corso.
"""

from datetime import date

from sqlalchemy import select, update

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.embedding import non_scaduta
from spesometro_db.models import Offer

RIGHE_PER_BLOCCO = 1000
BLOCCHI_PER_PASSATA = 2


async def azzera_embedding_scaduti(
    session_factory: FabbricaSessioni,
    *,
    oggi: date,
    righe: int = RIGHE_PER_BLOCCO,
    blocchi: int = BLOCCHI_PER_PASSATA,
) -> int:
    """Toglie il vettore alle offerte scadute, di ogni utente, e restituisce a quante. L'offerta
    resta intera: il vettore pesa quasi tutta la riga e si ricalcola dal suo testo."""
    azzerati = 0
    for _ in range(blocchi):
        async with session_factory() as session, session.begin():
            scadute = (
                select(Offer.id)
                .where(Offer.embedding.is_not(None), ~non_scaduta(oggi))
                .limit(righe)
                .with_for_update(skip_locked=True)
            )
            tolte = await session.scalars(
                update(Offer)
                .where(Offer.id.in_(scadute))
                .values(embedding=None)
                .returning(Offer.id)
                .execution_options(synchronize_session=False)
            )
            nel_blocco = len(tolte.all())
        azzerati += nel_blocco
        if nel_blocco < righe:
            break
    return azzerati
