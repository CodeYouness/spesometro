"""Esecuzione dei `Job` dei volantini: preparazione e pagina (spec del salvataggio dei volantini).

**Preparazione** (`preparazione_volantino`): le pagine pronte nel bucket, poi la testata da
confermare nel `risultato` (forma in `spesometro_db.volantini`). Il `Flyer` non nasce qui.

**Pagina** (`estrazione_pagina_volantino`): scarica la pagina, `estrai_pagina_volantino` con il
provider di visione, salva le offerte valide (`salva_offerte_pagina`, idempotente), completa
con il `risultato` ed elimina il file. Errori: la stessa classificazione dell'estrazione dello
scontrino (`fallimento_di`): passeggeri di nuovo in coda, quelli senza rimedio `failed` subito;
una pagina fallita tiene il suo file per la riprova. Quando una pagina si chiude (`done` o
`failed` definitivo) si accoda il `matching_volantino`, se era l'ultima.

`risultato` di una pagina: `modello`, `versione_prompt`, `costo_usd` (stringa decimale),
`tempo_s`, `offerte_salvate`, `scartate_per_motivo` (motivo → quante).
"""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any

from spesometro_core import StatoJob
from spesometro_core.estrazione_pagina_volantino import EsitoPagina, estrai_pagina_volantino
from spesometro_core.provider.base import Provider
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import (
    CHIAVE_ESITO,
    CHIAVE_FLYER_ID,
    CHIAVE_PAGINE,
    EsitoPreparazione,
    accoda_matching_se_finito,
    salva_offerte_pagina,
)

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.esecuzione import Decisione, fallimento_di
from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import elimina_file

log = logging.getLogger(__name__)

ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"


def risultato_preparazione(pagine: list[str]) -> dict[str, Any]:
    """La preparazione riuscita: pagine pronte, testata da confermare."""
    return {
        CHIAVE_ESITO: EsitoPreparazione.DA_CONFERMARE.value,
        CHIAVE_PAGINE: pagine,
        "numero_pagine": len(pagine),
        "testata": None,
    }


async def esegui_preparazione(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
    orologio: Orologio,
) -> None:
    """Prepara il volantino: pagine pronte e testata da confermare."""
    payload = job.payload or {}
    pagine = list(payload.get(CHIAVE_PAGINE) or [])
    if await completa(session_factory, job.id, risultato_preparazione(pagine)):
        log.info("Job %s: testata da confermare (%d pagine)", job.id, len(pagine))
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)


def risultato_pagina(esito: EsitoPagina, salvate: int) -> dict[str, Any]:
    return {
        "modello": esito.modello,
        "versione_prompt": esito.versione_prompt,
        "costo_usd": str(esito.costo_usd),
        "tempo_s": round(esito.tempo_s, 3),
        "offerte_salvate": salvate,
        "scartate_per_motivo": {m.value: n for m, n in esito.scartate_per_motivo.items()},
    }


async def esegui_pagina(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
    orologio: Orologio,
) -> None:
    """Estrae la pagina del payload e ne salva le offerte; nei log solo id e tipi."""
    payload = job.payload or {}
    flyer_id = uuid.UUID(payload[CHIAVE_FLYER_ID])
    percorso: str = payload["percorso"]
    try:
        dati = await storage.scarica(percorso)
        esito = await estrai_pagina_volantino(provider, dati)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        await _registra_fallimento(job, errore, flyer_id, session_factory, adesso=orologio())
        return
    salvate = await salva_offerte_pagina(
        session_factory,
        user_id=job.user_id,
        flyer_id=flyer_id,
        pagina=int(payload["pagina"]),
        offerte=esito.pagina.offerte,
    )
    risultato = risultato_pagina(esito, salvate or 0)
    if salvate is None:
        risultato["volantino_eliminato"] = True
    if not await completa(session_factory, job.id, risultato):
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    log.info("Job %s: pagina estratta, %s offerte salvate", job.id, salvate)
    await elimina_file(storage, [percorso], job_id=job.id)
    await accoda_matching_se_finito(session_factory, user_id=job.user_id, flyer_id=flyer_id)


async def _registra_fallimento(
    job: JobPreso,
    errore: Exception,
    flyer_id: uuid.UUID,
    session_factory: FabbricaSessioni,
    *,
    adesso: datetime,
) -> None:
    fallimento = fallimento_di(errore)
    stato: StatoJob | None
    if fallimento.decisione is Decisione.FALLISCI_SUBITO:
        scritto = await fallisci(
            session_factory, job.id, fallimento.errore, risultato=fallimento.risultato
        )
        stato = StatoJob.FAILED if scritto else None
    else:
        stato = await rimetti_in_coda(session_factory, job.id, fallimento.errore, adesso=adesso)
    if stato is None:
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    log.warning("Job %s: pagina non estratta (%s), ora %s", job.id, type(errore).__name__, stato)
    if stato is StatoJob.FAILED:
        # La pagina tiene il suo file per la riprova; il volantino può essere finito.
        await accoda_matching_se_finito(session_factory, user_id=job.user_id, flyer_id=flyer_id)
