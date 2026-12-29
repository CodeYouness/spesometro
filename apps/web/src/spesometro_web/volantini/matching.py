"""Esecuzione dei `Job` di abbinamento delle offerte ai gruppi (spec del salvataggio dei
volantini, «Abbinamento offerta → gruppo»).

`matching_volantino` (payload `{"flyer_id": ...}`): le offerte senza gruppo del volantino, a
fine estrazione. `matching_offerte_valide` (payload vuoto): le offerte senza gruppo dell'utente
con `validita_a` ≥ oggi in Italia, quando nascono o cambiano gruppi. L'orchestrazione sta in
`spesometro_db.matching_offerte.abbina_offerte`; qui la politica degli errori e il `risultato`.

Errori: la politica del matching degli scontrini (`errore_passeggero`): rete, 429, 5xx e
connessione al database di nuovo in coda; il resto `failed` subito col solo tipo. Rieseguire è
sicuro: si lavora solo sulle offerte ancora senza gruppo.

`risultato`: `offerte`, `offerte_per_passo` (`alias`, `trigrammi`, `modello`), `abbinate`,
`non_mappate`, `unita_incompatibili` (abbinate con un'unità diversa da quella del gruppo: solo
un'informazione), `non_valide`, `modello`, `versione_prompt` (`matching-offerte-v1`),
`costo_usd` (stringa decimale), `tempo_s`. Il `matching_volantino` con un `Incorporatore`
incorpora poi le offerte del volantino senza embedding (ADR 0031): `embedding_offerte` dice
quante, e il costo dell'embedding si somma a `costo_usd`; un errore dell'embedding non fa fallire
il `Job` (le offerte restano senza, le riprende il notturno).
"""

import asyncio
import logging
import uuid
from datetime import date
from typing import Any

from spesometro_core.matching_offerte import PassoOfferta
from spesometro_core.provider.base import Provider
from spesometro_core.provider.chat import Incorporatore
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.matching_offerte import EsitoMatchingOfferte, abbina_offerte
from spesometro_db.volantini import CHIAVE_FLYER_ID

from spesometro_web.matching.esecuzione import errore_passeggero
from spesometro_web.orologio import Orologio
from spesometro_web.volantini.embedding import embedding_dopo_il_matching

log = logging.getLogger(__name__)

ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"
ERRORE_PAYLOAD = "payload senza flyer_id valido"


def risultato_matching_offerte(esito: EsitoMatchingOfferte) -> dict[str, Any]:
    return {
        "offerte": esito.offerte,
        "offerte_per_passo": {p.value: esito.per_passo[p] for p in PassoOfferta},
        "abbinate": esito.abbinate,
        "non_mappate": esito.non_mappate,
        "unita_incompatibili": esito.unita_incompatibili,
        "non_valide": esito.non_valide,
        "modello": esito.modello,
        "versione_prompt": esito.versione_prompt,
        "costo_usd": str(esito.costo_usd),
        "tempo_s": round(esito.tempo_s, 3),
    }


def _flyer_id(job: JobPreso) -> uuid.UUID | None:
    valore = (job.payload or {}).get(CHIAVE_FLYER_ID)
    try:
        return uuid.UUID(valore) if isinstance(valore, str) else None
    except ValueError:
        return None


async def esegui_matching_volantino(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    provider: Provider | None,
    orologio: Orologio,
    incorporatore: Incorporatore | None = None,
) -> None:
    """Abbina le offerte del volantino del payload; `provider` è il modello di testo. Con
    `incorporatore`, poi l'embedding delle offerte del volantino."""
    flyer_id = _flyer_id(job)
    if flyer_id is None:
        if await fallisci(session_factory, job, ERRORE_PAYLOAD):
            log.warning("Job %s: %s", job.id, ERRORE_PAYLOAD)
        return
    await _esegui(
        job, session_factory, provider, orologio, flyer_id=flyer_id, incorporatore=incorporatore
    )


async def esegui_matching_offerte_valide(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    provider: Provider | None,
    orologio: Orologio,
) -> None:
    """Riprova l'abbinamento delle offerte dell'utente ancora valide oggi (Europe/Rome)."""
    oggi = oggi_in_italia(orologio())
    await _esegui(job, session_factory, provider, orologio, valide_il=oggi)


async def _esegui(
    job: JobPreso,
    session_factory: FabbricaSessioni,
    provider: Provider | None,
    orologio: Orologio,
    *,
    flyer_id: uuid.UUID | None = None,
    valide_il: date | None = None,
    incorporatore: Incorporatore | None = None,
) -> None:
    try:
        esito = await abbina_offerte(
            session_factory,
            provider,
            user_id=job.user_id,
            flyer_id=flyer_id,
            valide_il=valide_il,
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Solo il tipo: il messaggio potrebbe portare testi delle offerte.
        tipo = type(errore).__name__
        if not errore_passeggero(errore):
            scritto = await fallisci(session_factory, job, tipo)
            log.warning("Job %s: abbinamento delle offerte fallito (%s)", job.id, tipo)
            if not scritto:
                log.warning(ESECUZIONE_TARDIVA, job.id)
            return
        stato = await rimetti_in_coda(session_factory, job, tipo, adesso=orologio())
        if stato is None:
            log.warning(ESECUZIONE_TARDIVA, job.id)
        else:
            log.warning("Job %s: abbinamento non riuscito (%s), ora %s", job.id, tipo, stato)
        return
    risultato = risultato_matching_offerte(esito)
    embedding = await embedding_dopo_il_matching(
        session_factory, incorporatore, job=job, oggi=oggi_in_italia(orologio()), flyer_id=flyer_id
    )
    if embedding is not None:
        risultato["embedding_offerte"] = embedding.offerte
        risultato["costo_usd"] = str(esito.costo_usd + embedding.costo_usd)
    if await completa(session_factory, job, risultato):
        log.info(
            "Job %s: offerte abbinate %s su %s, non mappate %s",
            job.id,
            esito.abbinate,
            esito.offerte,
            esito.non_mappate,
        )
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)
