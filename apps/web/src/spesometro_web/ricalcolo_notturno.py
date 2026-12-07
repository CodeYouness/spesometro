"""Ricalcolo del magazzino come `Job` (ADR 0029 punto 6): l'esecutore del tipo
`ricalcolo_magazzino` e la pianificazione notturna del worker.

Il `Job` lo accodano la pianificazione notturna (`pianifica_ricalcoli_notturni`, alle 3 ora
italiana, un `Job` per utente) e «Ricalcola ora» (`spesometro_db.magazzino.accoda_ricalcolo`).

L'esecutore ricalcola con `oggi = oggi_in_italia(orologio())`, non col giorno del payload: il
giorno del payload serve solo all'idempotenza della pianificazione. Un `Job` ripreso dopo la
mezzanotte (o accodato prima di un'app spenta per ore) calcola «probabilmente finito» al giorno
in cui gira davvero, che è quello che la pagina mostrerà.

Ricalcolo e `done` nella stessa transazione (`completa_in_sessione`): o tutti e due, o nessuno.
Politica degli errori come il matching (`errore_passeggero`): un errore passeggero (connessione
al database, timeout) rimette il `Job` in coda finché restano tentativi; ogni altro errore si
ripeterebbe uguale, quindi `failed` subito col solo tipo. `CancelledError` sale sempre.
"""

import asyncio
import logging
from datetime import date

from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import JobPreso, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni, completa_in_sessione
from spesometro_db.magazzino import (
    CHIAVE_GIORNO,
    TIPO_RICALCOLO_MAGAZZINO,
    accoda_ricalcoli_notturni,
    ricalcola_magazzino,
)

from spesometro_web.matching.esecuzione import errore_passeggero
from spesometro_web.orologio import Orologio

log = logging.getLogger(__name__)

__all__ = [
    "TIPO_RICALCOLO_MAGAZZINO",
    "esegui_ricalcolo_magazzino",
    "pianifica_ricalcoli_notturni",
]

ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"


class _NonPiuRunning(Exception):
    """Annulla la transazione del ricalcolo di un `Job` che non è più `running`."""


async def esegui_ricalcolo_magazzino(
    job: JobPreso, *, session_factory: FabbricaSessioni, orologio: Orologio
) -> None:
    """Ricalcola il magazzino dell'utente del `Job` e lo completa, in una transazione.

    `risultato`: `{"giorno": "AAAA-MM-GG"}`, il giorno italiano usato per il ricalcolo. Se il
    `Job` non è più `running` (lease scaduto e ripreso altrove) la transazione si annulla: il
    ricalcolo lo rifà chi ha il `Job`.
    """
    oggi = oggi_in_italia(orologio())
    try:
        async with session_factory() as session, session.begin():
            await ricalcola_magazzino(session, user_id=job.user_id, oggi=oggi)
            if not await completa_in_sessione(session, job.id, {CHIAVE_GIORNO: oggi.isoformat()}):
                raise _NonPiuRunning
    except asyncio.CancelledError:
        raise
    except _NonPiuRunning:
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    except Exception as errore:
        # Solo il tipo: il messaggio potrebbe portare dati degli scontrini.
        tipo = type(errore).__name__
        if not errore_passeggero(errore):
            if await fallisci(session_factory, job.id, tipo):
                log.warning("Job %s: ricalcolo del magazzino fallito (%s)", job.id, tipo)
            else:
                log.warning(ESECUZIONE_TARDIVA, job.id)
            return
        stato = await rimetti_in_coda(session_factory, job.id, tipo, adesso=orologio())
        if stato is None:
            log.warning(ESECUZIONE_TARDIVA, job.id)
        else:
            log.warning("Job %s: ricalcolo non riuscito (%s), ora %s", job.id, tipo, stato)
        return
    log.info("Job %s: magazzino ricalcolato al %s", job.id, oggi)


async def pianifica_ricalcoli_notturni(*, session_factory: FabbricaSessioni, giorno: date) -> None:
    """La pianificazione del worker: i `Job` notturni di `giorno`, in una transazione sua. Gli
    errori salgono al worker, che riprova al giro dopo."""
    async with session_factory() as session, session.begin():
        accodati = await accoda_ricalcoli_notturni(session, giorno=giorno)
    log.info("Ricalcolo notturno del %s: %d Job accodati", giorno, accodati)
