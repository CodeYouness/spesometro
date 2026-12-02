"""Esecuzione di un `Job` di estrazione: dall'originale nello Storage alla bozza nel `risultato`.

Flusso: scarica l'originale → `estrai_scontrino` con il `Provider` (il retry sulla discrepanza è
già dentro) → completa con il `risultato`. Il controllo della chiave naturale tra estrazione e
completamento è del ticket 10; gli errori tipizzati e i nuovi tentativi del ticket 09: entrambi
stanno qui, in `esegui_estrazione`. Il worker non conosce il tipo di lavoro.

Forma del `risultato` (ADR 0020), un oggetto JSON:

- `estrazione_grezza`: il JSON redatto dell'ultimo tentativo, così come prodotto dalla funzione;
- `modello`, `versione_prompt`;
- `discrepanza`, `costo_usd`: importi come stringhe decimali (mai `float`);
- `tentativi`: i tentativi dell'estrazione (1 o 2), non quelli del `Job`;
- `esito`: un valore di `EsitoBozza`; per `confermata` e `duplicata` anche `receipt_id`.
"""

import logging
from enum import StrEnum
from typing import Any

from spesometro_core.estrazione_scontrino import EsitoEstrazione, estrai_scontrino
from spesometro_core.provider.base import Provider
from spesometro_db import JobPreso, completa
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

    Nessun dato dello scontrino nei log: solo l'id del `Job`.
    """
    payload = job.payload or {}
    dati = await storage.scarica(payload["percorso"])
    esito = await estrai_scontrino(provider, dati)
    await completa(session_factory, job.id, risultato_estrazione(esito))
    log.info("Job %s: bozza da confermare", job.id)
