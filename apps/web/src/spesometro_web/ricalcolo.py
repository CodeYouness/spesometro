"""Ricalcolo del magazzino dopo il matching, dopo la revisione e all'apertura di `/magazzino` e
`/lista` (ADR 0022 punto 6).

L'unico punto del pacchetto web che compone `spesometro_db.magazzino.ricalcola_magazzino` con
chi cambia gli acquisti, il `Job` di matching (`matching.esecuzione`) e le azioni della pagina
di revisione (`revisione.dialoghi.ContestoRevisione`), e con chi li legge, le pagine del
magazzino (`magazzino.pagina_magazzino`, `lista.grafo`). `spesometro_db` non importa
da qui.

Il ricalcolo gira dopo il commit dell'azione, in una transazione sua: se fallisce l'azione (o il
`Job`) resta riuscita, l'errore finisce nei log e il prossimo ricalcolo rimedia, perché
`ricalcola_magazzino` riallinea tutto `inventory_item` dell'utente. Le pagine ricalcolano prima
di leggere: rimediano a un ricalcolo fallito e alle righe abbinate prima del magazzino; è
idempotente e non scrive se nulla è cambiato. Se fallisce, la pagina mostra quello che c'è.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import date

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.magazzino import ricalcola_magazzino

log = logging.getLogger(__name__)

# Come `ricalcola_magazzino_dopo`: True se riuscito; non solleva, salvo `CancelledError`.
type Ricalcolo = Callable[[FabbricaSessioni, uuid.UUID, date], Awaitable[bool]]


async def ricalcola_magazzino_dopo(
    session_factory: FabbricaSessioni, user_id: uuid.UUID, oggi: date
) -> bool:
    """`ricalcola_magazzino` in una transazione propria, con `oggi` il giorno italiano di chi
    chiama (`oggi_in_italia(orologio())`, per «probabilmente finito»); True se riuscito. Ogni
    errore diverso da `CancelledError` finisce nei log col solo tipo e dà False;
    `CancelledError` sale sempre."""
    try:
        async with session_factory() as session, session.begin():
            await ricalcola_magazzino(session, user_id=user_id, oggi=oggi)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Solo il tipo: il messaggio potrebbe portare righe degli scontrini.
        log.warning("Ricalcolo del magazzino non riuscito: %s", type(errore).__name__)
        return False
    return True
