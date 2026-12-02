"""Esecuzione di un `Job` `matching_scontrino`: abbina le righe di un `Receipt` confermato.

Il `Job` nasce nella stessa transazione della conferma dello scontrino (`conferma_bozza`) con
payload `{"receipt_id": "<uuid>"}` e gira nello stesso worker della coda, fino a 3 tentativi.
L'orchestrazione sta in `spesometro_db.matching.abbina_scontrino` (l'eval la rigioca senza
NiceGUI); qui solo la politica degli errori e il `risultato`.

Politica degli errori (spec del matching, «Chiamata al modello»): una riga o un blocco non validi
non sono errori del `Job`, che finisce `done` con i conteggi; ogni eccezione (rete, 429 dopo il
backoff dell'SDK, database) rimette il `Job` in coda finché restano tentativi: rieseguirlo è
sicuro, lavora solo sulle righe ancora da abbinare. Un payload senza `Receipt` o un `Receipt`
che non è dell'utente del `Job` → `failed` subito, nulla scritto nel catalogo.

Forma del `risultato`, un oggetto JSON:

- `receipt_id`, `modello`, `versione_prompt` (`matching-v1`);
- `costo_usd`: stringa decimale (mai `float`), zero se il modello non è stato chiamato;
- `righe_per_passo`: righe trattate per ogni `Passo` (`non_prodotto`, `alias`, `trigrammi`,
  `modello_candidati`, `modello_nuovo`), anche quelli a zero;
- `righe_non_valide`: righe rimaste da abbinare; `motivi_non_valide`: le stesse per motivo.
"""

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import Mapping
from typing import Any

from spesometro_core.decisione_matching import Passo
from spesometro_core.provider.base import Provider
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.matching import EsitoMatching, abbina_scontrino

from spesometro_web.orologio import Orologio

log = logging.getLogger(__name__)

# Il tipo di `Job` di questo modulo: chi accoda (la conferma) e chi esegue usano questo nome.
TIPO_MATCHING = "matching_scontrino"
CHIAVE_RECEIPT_ID = "receipt_id"
ERRORE_PAYLOAD = "payload senza receipt_id valido"
ERRORE_RECEIPT = "Receipt non trovato tra quelli dell'utente"
ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"


def payload_matching(receipt_id: uuid.UUID) -> dict[str, Any]:
    """Il payload del `Job` di matching: solo l'id del `Receipt`."""
    return {CHIAVE_RECEIPT_ID: str(receipt_id)}


def receipt_id_del_payload(payload: Mapping[str, Any] | None) -> uuid.UUID | None:
    """L'id del `Receipt` dal payload; `None` se manca o non è un UUID."""
    valore = (payload or {}).get(CHIAVE_RECEIPT_ID)
    if not isinstance(valore, str):
        return None
    try:
        return uuid.UUID(valore)
    except ValueError:
        return None


def risultato_matching(esito: EsitoMatching) -> dict[str, Any]:
    """Il `risultato` del `Job` dall'esito riga per riga: conteggi, costo, modello, prompt."""
    per_passo = Counter(r.passo for r in esito.righe if r.passo is not None)
    motivi = Counter(r.motivo.value for r in esito.righe if r.passo is None and r.motivo)
    return {
        CHIAVE_RECEIPT_ID: str(esito.receipt_id),
        "modello": esito.modello,
        "versione_prompt": esito.versione_prompt,
        "costo_usd": str(esito.costo_usd),
        "righe_per_passo": {passo.value: per_passo[passo] for passo in Passo},
        "righe_non_valide": sum(1 for r in esito.righe if r.passo is None),
        "motivi_non_valide": dict(motivi),
    }


async def esegui_matching(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    provider: Provider,
    orologio: Orologio,
) -> None:
    """Abbina le righe del `Receipt` del payload e completa il `Job` con il `risultato`.

    `provider` è il modello di testo (`TEXT_PROVIDER`). `CancelledError` sale sempre: il `Job`
    resta `running` finché il lease scade. Nei log solo l'id del `Job`, i conteggi e i tipi
    degli errori: mai righe dello scontrino.
    """
    receipt_id = receipt_id_del_payload(job.payload)
    if receipt_id is None:
        await _fallisci(session_factory, job, ERRORE_PAYLOAD)
        return
    try:
        esito = await abbina_scontrino(
            session_factory, provider, user_id=job.user_id, receipt_id=receipt_id
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        tipo = type(errore).__name__
        stato = await rimetti_in_coda(session_factory, job.id, tipo, adesso=orologio())
        if stato is None:
            log.warning(ESECUZIONE_TARDIVA, job.id)
        else:
            log.warning("Job %s: matching non riuscito (%s), ora %s", job.id, tipo, stato)
        return
    if esito is None:
        await _fallisci(session_factory, job, ERRORE_RECEIPT)
        return
    risultato = risultato_matching(esito)
    if not await completa(session_factory, job.id, risultato):
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    log.info(
        "Job %s: matching eseguito, righe per passo %s, non valide %s",
        job.id,
        risultato["righe_per_passo"],
        risultato["righe_non_valide"],
    )


async def _fallisci(session_factory: FabbricaSessioni, job: JobPreso, errore: str) -> None:
    if await fallisci(session_factory, job.id, errore):
        log.warning("Job %s: matching fallito (%s)", job.id, errore)
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)
