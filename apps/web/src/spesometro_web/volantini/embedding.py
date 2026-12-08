"""Embedding delle offerte (ADR 0031): l'esecutore del `Job` `embedding_offerte` e il passo di
embedding a fine `matching_volantino`.

`embedding_offerte` (payload vuoto) incorpora le offerte dell'utente valide oggi (Europe/Rome)
ancora senza embedding. Lo accodano la pianificazione notturna e `python -m
spesometro_db.embedding`. Politica degli errori del matching (`errore_passeggero`): rete, 429,
5xx e connessione al database di nuovo in coda; il resto `failed` subito col solo tipo.
Rieseguire è sicuro: si scrivono solo le offerte ancora senza.

`risultato`: `offerte` (incorporate), `token`, `modello`, `costo_usd` (stringa decimale).
"""

import asyncio
import logging
from datetime import date
from typing import Any

from spesometro_core.provider.chat import Incorporatore
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.embedding import EsitoEmbedding, accoda_embedding_mancanti, incorpora_offerte

from spesometro_web.matching.esecuzione import errore_passeggero
from spesometro_web.orologio import Orologio

log = logging.getLogger(__name__)

ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"


def risultato_embedding(esito: EsitoEmbedding) -> dict[str, Any]:
    return {
        "offerte": esito.offerte,
        "token": esito.token,
        "modello": esito.modello,
        "costo_usd": str(esito.costo_usd),
    }


async def esegui_embedding_offerte(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    incorporatore: Incorporatore,
    orologio: Orologio,
) -> None:
    """Incorpora le offerte dell'utente valide oggi ancora senza embedding."""
    try:
        esito = await incorpora_offerte(
            session_factory,
            incorporatore,
            user_id=job.user_id,
            valide_il=oggi_in_italia(orologio()),
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Solo il tipo: il messaggio potrebbe portare testi delle offerte.
        tipo = type(errore).__name__
        if not errore_passeggero(errore):
            if not await fallisci(session_factory, job.id, tipo):
                log.warning(ESECUZIONE_TARDIVA, job.id)
            log.warning("Job %s: embedding delle offerte fallito (%s)", job.id, tipo)
            return
        stato = await rimetti_in_coda(session_factory, job.id, tipo, adesso=orologio())
        if stato is None:
            log.warning(ESECUZIONE_TARDIVA, job.id)
        else:
            log.warning("Job %s: embedding non riuscito (%s), ora %s", job.id, tipo, stato)
        return
    if await completa(session_factory, job.id, risultato_embedding(esito)):
        log.info("Job %s: %s offerte incorporate", job.id, esito.offerte)
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)


async def embedding_dopo_il_matching(
    session_factory: FabbricaSessioni,
    incorporatore: Incorporatore | None,
    *,
    job: JobPreso,
    flyer_id: Any = None,
    valide_il: date | None = None,
) -> EsitoEmbedding | None:
    """Il passo di embedding a fine abbinamento: le offerte del volantino (o valide il giorno)
    senza embedding. `None` senza incorporatore o se fallisce: un errore dell'embedding non fa
    fallire il matching (nel log il solo tipo); le offerte restano senza e le riprende il
    notturno. `CancelledError` sale."""
    if incorporatore is None:
        return None
    try:
        return await incorpora_offerte(
            session_factory,
            incorporatore,
            user_id=job.user_id,
            flyer_id=flyer_id,
            valide_il=valide_il,
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning(
            "Job %s: embedding delle offerte non riuscito: %s", job.id, type(errore).__name__
        )
        return None


async def pianifica_embedding_notturni(*, session_factory: FabbricaSessioni, giorno: date) -> int:
    """I `Job` `embedding_offerte` di `giorno` per chi ha offerte valide senza embedding, in una
    transazione sua; gli errori salgono alla pianificazione."""
    async with session_factory() as session, session.begin():
        accodati = await accoda_embedding_mancanti(session, giorno=giorno)
    log.info("Embedding delle offerte del %s: %d Job accodati", giorno, accodati)
    return accodati
