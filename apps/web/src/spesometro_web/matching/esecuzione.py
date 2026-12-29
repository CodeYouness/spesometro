"""Esecuzione di un `Job` `matching_scontrino`: abbina le righe di un `Receipt` confermato.

Il `Job` nasce nella stessa transazione della conferma dello scontrino (`conferma_bozza`) con
payload `{"receipt_id": "<uuid>", "righe": <quante>}` e gira nello stesso worker della coda,
fino a 3 tentativi.
L'orchestrazione sta in `spesometro_db.matching.abbina_scontrino` (l'eval la rigioca senza
NiceGUI); qui solo la politica degli errori e il `risultato`.

Politica degli errori (spec del matching, «Chiamata al modello»): una riga o un blocco non validi
non sono errori del `Job`, che finisce `done` con i conteggi. Un errore passeggero
(`errore_passeggero`: rete, timeout, 429 dopo il backoff dell'SDK, 5xx, connessione al database)
rimette il `Job` in coda finché restano tentativi: rieseguirlo è sicuro, lavora solo sulle righe
ancora da abbinare. Ogni altro errore (4xx del servizio diverso da 429, vincolo violato in
scrittura, errore del codice) si ripeterebbe uguale pagando ogni volta la chiamata: `failed`
subito, con il solo tipo dell'errore. Un payload senza `Receipt` o un `Receipt` che non è
dell'utente del `Job` → `failed` subito, nulla scritto nel catalogo.

La politica è l'opposto di quella dell'estrazione (`salvataggio.esecuzione.fallimento_di`, dove
solo gli errori tipizzati falliscono subito e il resto si ritenta): per questo non la riusa.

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

import anthropic
import httpx2
import mistralai.client.errors as mistral_errors
import sqlalchemy.exc as sqlalchemy_exc
from spesometro_core.decisione_matching import Passo
from spesometro_core.provider.base import Provider
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.guardrail import CHIAVE_RIGHE
from spesometro_db.matching import EsitoMatching, abbina_scontrino

from spesometro_web.guardrail import controllo_spesa
from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo import Ricalcolo, ricalcola_magazzino_dopo

log = logging.getLogger(__name__)

# Il tipo di `Job` di questo modulo: chi accoda (la conferma) e chi esegue usano questo nome.
TIPO_MATCHING = "matching_scontrino"
CHIAVE_RECEIPT_ID = "receipt_id"
ERRORE_PAYLOAD = "payload senza receipt_id valido"
ERRORE_RECEIPT = "Receipt non trovato tra quelli dell'utente"
ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"


def payload_matching(receipt_id: uuid.UUID, righe: int) -> dict[str, Any]:
    """Il payload del `Job` di matching: l'id del `Receipt` e quante righe ha da abbinare, per la
    stima del costo finché è in coda."""
    return {CHIAVE_RECEIPT_ID: str(receipt_id), CHIAVE_RIGHE: righe}


def receipt_id_del_payload(payload: Mapping[str, Any] | None) -> uuid.UUID | None:
    """L'id del `Receipt` dal payload; `None` se manca o non è un UUID."""
    valore = (payload or {}).get(CHIAVE_RECEIPT_ID)
    if not isinstance(valore, str):
        return None
    try:
        return uuid.UUID(valore)
    except ValueError:
        return None


# Errori senza risposta del servizio o della connessione: rete, timeout.
_PASSEGGERI = (
    ConnectionError,
    TimeoutError,
    httpx2.TransportError,
    anthropic.APIConnectionError,  # anche `APITimeoutError`
    mistral_errors.NoResponseError,
    sqlalchemy_exc.OperationalError,
    sqlalchemy_exc.InterfaceError,
    sqlalchemy_exc.TimeoutError,  # attesa di una connessione del pool
)


def errore_passeggero(errore: Exception) -> bool:
    """Vero per un errore che può non ripetersi (funzione pura): rete, timeout, connessione al
    database, e le risposte HTTP 429 (limite di frequenza, dopo il backoff dell'SDK) e 5xx dei
    servizi (`status_code` degli errori di Anthropic e Mistral). Falso per tutto il resto: 4xx
    diversi da 429, vincoli violati, errori del codice."""
    if isinstance(errore, _PASSEGGERI):
        return True
    if isinstance(errore, sqlalchemy_exc.DBAPIError) and errore.connection_invalidated:
        return True
    stato = getattr(errore, "status_code", None)
    return isinstance(stato, int) and (stato == 429 or stato >= 500)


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
    ricalcola: Ricalcolo = ricalcola_magazzino_dopo,
) -> None:
    """Abbina le righe del `Receipt` del payload e completa il `Job` con il `risultato`.

    `provider` è il modello di testo (`TEXT_PROVIDER`). `CancelledError` sale sempre: il `Job`
    resta `running` finché il lease scade. Nei log solo l'id del `Job`, i conteggi e i tipi
    degli errori: mai righe dello scontrino.

    Se il `Job` ha scritto qualcosa (`ha_scritto`), dopo il `risultato` si ricalcola il
    magazzino dell'utente con `ricalcola` (ADR 0022 punto 6), in una transazione sua: un
    ricalcolo fallito non fa fallire il `Job`. Si ricalcola anche se il `risultato` è arrivato
    tardi: le righe le ha scritte comunque `abbina_scontrino`.
    """
    receipt_id = receipt_id_del_payload(job.payload)
    if receipt_id is None:
        await _fallisci(session_factory, job, ERRORE_PAYLOAD)
        return
    try:
        esito = await abbina_scontrino(
            session_factory,
            provider,
            user_id=job.user_id,
            receipt_id=receipt_id,
            controllo=controllo_spesa(job.user_id, orologio()),
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Nel `Job` e nei log solo il tipo: il messaggio potrebbe portare righe dello scontrino.
        tipo = type(errore).__name__
        if not errore_passeggero(errore):
            await _fallisci(session_factory, job, tipo)
            return
        stato = await rimetti_in_coda(session_factory, job, tipo, adesso=orologio())
        if stato is None:
            log.warning(ESECUZIONE_TARDIVA, job.id)
        else:
            log.warning("Job %s: matching non riuscito (%s), ora %s", job.id, tipo, stato)
        return
    if esito is None:
        await _fallisci(session_factory, job, ERRORE_RECEIPT)
        return
    risultato = risultato_matching(esito)
    if await completa(session_factory, job, risultato):
        log.info(
            "Job %s: matching eseguito, righe per passo %s, non valide %s",
            job.id,
            risultato["righe_per_passo"],
            risultato["righe_non_valide"],
        )
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)
    # `ricalcola` gestisce da sé gli errori (False, nel log il tipo): qui nessuna seconda
    # protezione; `CancelledError` sale.
    if ha_scritto(esito) and not await ricalcola(
        session_factory, job.user_id, oggi_in_italia(orologio())
    ):
        log.warning("Job %s: magazzino non ricalcolato", job.id)


def ha_scritto(esito: EsitoMatching) -> bool:
    """Il `Job` ha scritto qualcosa: almeno una riga trattata da un passo (anche «non
    prodotto»). Solo allora gli acquisti possono essere cambiati e il magazzino si ricalcola."""
    return any(r.passo is not None for r in esito.righe)


async def _fallisci(session_factory: FabbricaSessioni, job: JobPreso, errore: str) -> None:
    if await fallisci(session_factory, job, errore):
        log.warning("Job %s: matching fallito (%s)", job.id, errore)
    else:
        log.warning(ESECUZIONE_TARDIVA, job.id)
