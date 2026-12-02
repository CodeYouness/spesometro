"""Esecuzione di un `Job` di estrazione: dall'originale nello Storage alla bozza nel `risultato`.

Flusso: scarica l'originale → `estrai_scontrino` con il `Provider` (il retry sulla discrepanza è
già dentro) → completa con il `risultato`. Il controllo della chiave naturale tra estrazione e
completamento è del ticket 10. Il worker non conosce il tipo di lavoro: la politica degli errori
sta qui (`fallimento_di`, ADR 0020): un errore senza rimedio porta il `Job` a `failed` subito, uno
passeggero lo rimette in coda finché restano tentativi; quando il `Job` è `failed` l'originale
esce dallo Storage. Il backoff tra un tentativo e l'altro è quello dell'SDK (dentro il
`Provider`) e il giro del worker: nessun ciclo di retry scritto a mano.

Forma del `risultato` (ADR 0020), un oggetto JSON:

- `estrazione_grezza`: il JSON redatto dell'ultimo tentativo, così come prodotto dalla funzione;
- `modello`, `versione_prompt`;
- `discrepanza`, `costo_usd`: importi come stringhe decimali (mai `float`);
- `tentativi`: i tentativi dell'estrazione (1 o 2), non quelli del `Job`;
- `esito`: un valore di `EsitoBozza`; per `confermata` e `duplicata` anche `receipt_id`.

Un `Job` fallito per un errore tipizzato dell'estrazione ha invece `risultato` con i soli
`costo_usd` e `tentativi` dell'estrazione; senza costo (errore d'immagine, errore passeggero)
`risultato` resta vuoto.
"""

import asyncio
import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from spesometro_core import StatoJob
from spesometro_core.errori_estrazione import ErroreEstrazione
from spesometro_core.estrazione_scontrino import EsitoEstrazione, estrai_scontrino
from spesometro_core.provider.base import Provider
from spesometro_core.riduzione_immagine import ErroreImmagine
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

CHIAVE_ESITO = "esito"
CHIAVE_RECEIPT_ID = "receipt_id"


class EsitoBozza(StrEnum):
    """Esito della bozza nel `risultato` di un `Job` `done` (lo `stato` resta a quattro valori)."""

    DA_CONFERMARE = "da_confermare"
    CONFERMATA = "confermata"
    SCARTATA = "scartata"
    DUPLICATA = "duplicata"
    SCADUTA = "scaduta"


class Decisione(StrEnum):
    """Cosa fare di un `Job` di estrazione la cui esecuzione ha sollevato un'eccezione."""

    FALLISCI_SUBITO = "fallisci_subito"
    RIMETTI_IN_CODA = "rimetti_in_coda"


@dataclass(frozen=True, slots=True)
class Fallimento:
    """Decisione, testo per la colonna `errore` e `risultato` del `Job` (o `None`)."""

    decisione: Decisione
    errore: str
    risultato: dict[str, Any] | None = None


def fallimento_di(errore: Exception) -> Fallimento:
    """Cosa fare di un'eccezione dell'esecuzione (funzione pura).

    Senza rimedio, e quindi `failed` subito: gli errori tipizzati dell'estrazione e l'errore
    d'immagine (scontrino troppo lungo compreso). Il loro messaggio è di `core`, che ci mette solo
    nomi di campo e codici: entra in `errore` dopo il tipo. Il costo di un errore tipizzato va nel
    `risultato`; l'errore d'immagine non ne ha.

    Ogni altro errore (rete, limite di frequenza dopo il backoff dell'SDK, Storage) è passeggero:
    di nuovo in coda finché restano tentativi. In `errore` solo il tipo: il messaggio di
    un'eccezione qualunque potrebbe portare dati dello scontrino.

    `CancelledError` non è un `Exception` e non arriva qui: non è un errore del `Job`.
    """
    tipo = type(errore).__name__
    if isinstance(errore, ErroreEstrazione):
        risultato = {"costo_usd": str(errore.costo_usd), "tentativi": errore.tentativi}
        return Fallimento(Decisione.FALLISCI_SUBITO, f"{tipo}: {errore}", risultato)
    if isinstance(errore, ErroreImmagine):
        return Fallimento(Decisione.FALLISCI_SUBITO, f"{tipo}: {errore}")
    return Fallimento(Decisione.RIMETTI_IN_CODA, tipo)


def risultato_estrazione(esito: EsitoEstrazione) -> dict[str, Any]:
    """Il `risultato` di un'estrazione riuscita: una bozza `da_confermare`.

    Tutto viene dall'esito, che è già redatto: nessun valore non redatto entra nel `Job`.
    """
    return {
        "estrazione_grezza": dict(esito.estrazione_grezza),
        "modello": esito.modello,
        "versione_prompt": esito.versione_prompt,
        "discrepanza": str(esito.discrepanza),
        "tentativi": esito.tentativi,
        "costo_usd": str(esito.costo_usd),
        CHIAVE_ESITO: EsitoBozza.DA_CONFERMARE.value,
    }


async def esegui_estrazione(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
) -> None:
    """Scarica l'originale, estrae e completa il `Job` con la bozza `da_confermare`.

    Un'eccezione dell'estrazione non sale al worker: decide `fallimento_di`. `CancelledError`
    invece sale sempre e il `Job` resta `running` finché il lease scade. Un errore del database
    sale anch'esso. Nessun dato dello scontrino nei log: solo l'id del `Job` e i tipi.
    """
    payload = job.payload or {}
    try:
        dati = await storage.scarica(payload["percorso"])
        esito = await estrai_scontrino(provider, dati)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        await _registra_fallimento(job, errore, session_factory=session_factory, storage=storage)
        return
    await completa(session_factory, job.id, risultato_estrazione(esito))
    log.info("Job %s: bozza da confermare", job.id)


async def _registra_fallimento(
    job: JobPreso, errore: Exception, *, session_factory: FabbricaSessioni, storage: Storage
) -> None:
    fallimento = fallimento_di(errore)
    if fallimento.decisione is Decisione.FALLISCI_SUBITO:
        await fallisci(session_factory, job.id, fallimento.errore, risultato=fallimento.risultato)
        stato = StatoJob.FAILED
    else:
        stato = await rimetti_in_coda(session_factory, job.id, fallimento.errore)
    log.warning(
        "Job %s: estrazione non riuscita (%s), ora %s", job.id, type(errore).__name__, stato
    )
    percorso = (job.payload or {}).get("percorso")
    if stato is StatoJob.FAILED and percorso is not None:
        # Il `Job` è già `failed`: se l'eliminazione non riesce, l'originale lo toglie la pulizia.
        await storage.elimina(percorso)
