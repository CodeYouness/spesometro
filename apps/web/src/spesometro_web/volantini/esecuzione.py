"""Esecuzione dei `Job` dei volantini: preparazione e pagina (spec del salvataggio dei volantini).

**Preparazione** (`preparazione_volantino`): le pagine pronte nel bucket, poi la testata da
confermare nel `risultato` (forma in `spesometro_db.volantini`). Il `Flyer` non nasce qui.

**Pagina** (`estrazione_pagina_volantino`): scarica la pagina, `estrai_pagina_volantino` con il
provider di visione, poi in una sola transazione le offerte valide, il `risultato` e, se era
l'ultima pagina aperta, il `matching_volantino` (`completa_pagina`); infine elimina il file.
Errori: la stessa classificazione dell'estrazione dello scontrino (`fallimento_di`), anche per
quelli del salvataggio: passeggeri di nuovo in coda, quelli senza rimedio `failed` subito; una
pagina fallita tiene il suo file per la riprova e chiude il volantino allo stesso modo
(`pagina_non_riuscita`).

`risultato` di una pagina: `modello`, `versione_prompt`, `costo_usd` (stringa decimale),
`tempo_s`, `offerte_salvate`, `scartate_per_motivo` (motivo → quante).
"""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any

from spesometro_core.estrazione_pagina_volantino import EsitoPagina, estrai_pagina_volantino
from spesometro_core.provider.base import Provider
from spesometro_core.rasterizzazione import ErrorePdf, TroppePagine, rasterizza_pdf
from spesometro_core.testata_volantino import EsitoTestata, proponi_testata
from spesometro_db import JobInterrotto, JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import (
    CHIAVE_ESITO,
    CHIAVE_FLYER_ID,
    CHIAVE_PAGINE,
    EsitoPreparazione,
    completa_pagina,
    pagina_non_riuscita,
)

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.esecuzione import Decisione, fallimento_di
from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import elimina_file, percorso_pagina

log = logging.getLogger(__name__)

ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"


def risultato_respinta(motivo: str) -> dict[str, Any]:
    """Il volantino respinto dopo la rasterizzazione (oltre il tetto di pagine)."""
    return {CHIAVE_ESITO: EsitoPreparazione.RESPINTA.value, "motivo": motivo, CHIAVE_PAGINE: []}


def risultato_preparazione(pagine: list[str], proposta: EsitoTestata | None) -> dict[str, Any]:
    """La preparazione riuscita: pagine pronte, testata da confermare. Con la proposta del
    modello anche modello, versione del prompt e costo; senza (chiamata fallita) `testata`
    vuota e i campi si compilano a mano."""
    risultato: dict[str, Any] = {
        CHIAVE_ESITO: EsitoPreparazione.DA_CONFERMARE.value,
        CHIAVE_PAGINE: pagine,
        "numero_pagine": len(pagine),
        "testata": None,
    }
    if proposta is not None:
        risultato |= {
            "testata": (
                None if proposta.testata is None else proposta.testata.model_dump(mode="json")
            ),
            "modello": proposta.modello,
            "versione_prompt": proposta.versione_prompt,
            "costo_usd": str(proposta.costo_usd),
            "tempo_s": round(proposta.tempo_s, 3),
        }
    return risultato


async def _proponi(
    job: JobPreso, provider: Provider, storage: Storage, prima: str
) -> EsitoTestata | None:
    """La testata proposta dal modello sulla prima pagina; `None` se la chiamata non riesce
    (modello, rete, immagine): la preparazione non fallisce per questo."""
    try:
        return await proponi_testata(provider, await storage.scarica(prima))
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Job %s: testata non proposta (%s)", job.id, type(errore).__name__)
        return None


async def esegui_preparazione(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
    orologio: Orologio,
) -> None:
    """Prepara il volantino: pagine pronte e testata da confermare.

    Un PDF si rasterizza in un thread; le pagine vanno nel bucket accanto al PDF, che poi esce.
    Oltre il tetto di pagine: esito `respinta` col motivo, nessun file rimasto. Un PDF
    illeggibile: `failed` subito. Errori dello Storage: passeggeri, di nuovo in coda (le pagine
    si riscrivono allo stesso percorso).
    """
    payload = job.payload or {}
    pdf: str | None = payload.get("pdf")
    try:
        pagine = list(payload.get(CHIAVE_PAGINE) or [])
        if pdf is not None:
            pagine = await _rasterizza(job, pdf, storage)
    except asyncio.CancelledError:
        raise
    except TroppePagine as errore:
        if await completa(session_factory, job, risultato_respinta(str(errore))):
            await elimina_file(storage, [pdf] if pdf else [], job_id=job.id)
        return
    except ErrorePdf as errore:
        if await fallisci(session_factory, job, f"ErrorePdf: {errore}"):
            await elimina_file(storage, [pdf] if pdf else [], job_id=job.id)
        return
    except Exception as errore:
        tipo = type(errore).__name__
        stato = await rimetti_in_coda(session_factory, job, tipo, adesso=orologio())
        log.warning("Job %s: preparazione non riuscita (%s), ora %s", job.id, tipo, stato)
        return
    proposta = await _proponi(job, provider, storage, pagine[0]) if pagine else None
    if await completa(session_factory, job, risultato_preparazione(pagine, proposta)):
        log.info("Job %s: testata da confermare (%d pagine)", job.id, len(pagine))
        if pdf is not None:
            await elimina_file(storage, [pdf], job_id=job.id)
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)


async def _rasterizza(job: JobPreso, pdf: str, storage: Storage) -> list[str]:
    """Il PDF in pagine JPEG nel bucket, ai percorsi `pagina-NNN` del `Job`; restituisce i
    percorsi. La rasterizzazione gira in un thread (CLAUDE.md: niente `run.cpu_bound`). Se un
    caricamento non riesce, le pagine già caricate escono prima di rilanciare l'errore."""
    dati = await storage.scarica(pdf)
    jpeg = await asyncio.to_thread(rasterizza_pdf, dati)
    percorsi = [percorso_pagina(job.user_id, job.id, n) for n in range(1, len(jpeg) + 1)]
    caricati: list[str] = []
    try:
        for percorso, contenuto in zip(percorsi, jpeg, strict=True):
            await storage.carica(percorso, contenuto, "image/jpeg")
            caricati.append(percorso)
    except Exception:
        # Nessuna pagina a metà nel bucket: il tentativo dopo le riscrive tutte, e una
        # preparazione fallita conosce solo il PDF.
        await elimina_file(storage, caricati, job_id=job.id)
        raise
    return percorsi


def risultato_pagina(esito: EsitoPagina) -> dict[str, Any]:
    return {
        "modello": esito.modello,
        "versione_prompt": esito.versione_prompt,
        "costo_usd": str(esito.costo_usd),
        "tempo_s": round(esito.tempo_s, 3),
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
        scritto = await completa_pagina(
            session_factory,
            job,
            flyer_id=flyer_id,
            pagina=int(payload["pagina"]),
            offerte=esito.pagina.offerte,
            risultato=risultato_pagina(esito),
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        await _registra_fallimento(job, errore, flyer_id, session_factory, adesso=orologio())
        return
    if not scritto:
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    log.info("Job %s: pagina estratta, %d offerte", job.id, len(esito.pagina.offerte))
    await elimina_file(storage, [percorso], job_id=job.id)


async def _registra_fallimento(
    job: JobPreso,
    errore: Exception,
    flyer_id: uuid.UUID,
    session_factory: FabbricaSessioni,
    *,
    adesso: datetime,
) -> None:
    fallimento = fallimento_di(errore)
    # Se fallisce tiene il suo file per la riprova.
    stato = await pagina_non_riuscita(
        session_factory,
        job,
        flyer_id=flyer_id,
        errore=fallimento.errore,
        definitivo=fallimento.decisione is Decisione.FALLISCI_SUBITO,
        adesso=adesso,
        risultato=fallimento.risultato,
    )
    if stato is None:
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    log.warning("Job %s: pagina non estratta (%s), ora %s", job.id, type(errore).__name__, stato)


async def chiudi_pagina_interrotta(
    job: JobInterrotto, *, session_factory: FabbricaSessioni, orologio: Orologio
) -> None:
    """Una pagina a tentativi esauriti per il lease scaduto o un riavvio (fuori da
    `esegui_pagina`): `failed` come ogni pagina non letta, nella stessa transazione del matching
    se era l'ultima aperta. Tiene il suo file per la riprova."""
    await pagina_non_riuscita(
        session_factory,
        JobPreso(job.id, job.user_id, job.tipo, job.payload, job.tentativi),
        flyer_id=uuid.UUID((job.payload or {})[CHIAVE_FLYER_ID]),
        errore=job.errore,
        definitivo=True,
        adesso=orologio(),
    )
