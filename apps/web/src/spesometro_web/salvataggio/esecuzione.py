"""Esecuzione di un `Job` di estrazione: dall'originale nello Storage alla bozza nel `risultato`.

Flusso: scarica l'originale → `estrai_scontrino` con il `Provider` (il retry sulla discrepanza è
già dentro) → controlla la chiave naturale → completa con il `risultato`. Se data e ora ci sono e
lo scontrino è già tra i `Receipt` dell'utente, il `Job` è `done` con esito `duplicata` e
l'originale esce dallo Storage; senza data o ora il controllo si rimanda alla conferma. Il worker
non conosce il tipo di lavoro: la politica degli errori
sta qui (`fallimento_di`, ADR 0020): un errore senza rimedio porta il `Job` a `failed` subito, uno
passeggero lo rimette in coda finché restano tentativi; quando il `Job` è `failed` l'originale
esce dallo Storage. Tra un tentativo e l'altro c'è il backoff dell'SDK (dentro il `Provider`) e
l'attesa della coda (`attesa_prima_del_nuovo_tentativo`, dall'orologio del worker): nessun ciclo
di retry scritto a mano.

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
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from spesometro_core import StatoJob
from spesometro_core.errori_estrazione import ErroreEstrazione
from spesometro_core.estrazione_scontrino import EsitoEstrazione, estrai_scontrino
from spesometro_core.provider.base import Provider
from spesometro_core.riduzione_immagine import ErroreImmagine
from spesometro_core.scontrino import Scontrino
from spesometro_db import JobPreso, completa, fallisci, rimetti_in_coda
from spesometro_db.coda import FabbricaSessioni, con_secondo_tentativo
from spesometro_db.models import Receipt
from sqlalchemy import select

from spesometro_web.orologio import Orologio
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

CHIAVE_ESITO = "esito"
ESECUZIONE_TARDIVA = "Job %s: non più running (esecuzione arrivata tardi), nulla scritto"
CHIAVE_RECEIPT_ID = "receipt_id"

# Il tipo di `Job` di questo modulo: chi accoda, chi esegue e chi legge usano questo nome.
TIPO_ESTRAZIONE = "estrazione_scontrino"

# Le risposte che dipendono dalla richiesta: malformata, troppo grande, non elaborabile.
_RICHIESTA_SBAGLIATA = frozenset({400, 413, 422})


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

    Senza rimedio anche una richiesta sbagliata in sé (`status_code` in `_RICHIESTA_SBAGLIATA`):
    ripeterla uguale darebbe la stessa risposta. Gli altri 4xx no: un guasto di chiave o di
    credito vale per tutti i lavori e si ripara fuori, non deve chiuderli al primo colpo.

    Ogni altro errore (rete, limite di frequenza dopo il backoff dell'SDK, Storage, database) è
    passeggero: di nuovo in coda finché restano tentativi. In `errore` solo il tipo: il messaggio di
    un'eccezione qualunque potrebbe portare dati dello scontrino.

    `CancelledError` non è un `Exception` e non arriva qui: non è un errore del `Job`.
    """
    tipo = type(errore).__name__
    if isinstance(errore, ErroreEstrazione):
        risultato = {"costo_usd": str(errore.costo_usd), "tentativi": errore.tentativi}
        return Fallimento(Decisione.FALLISCI_SUBITO, f"{tipo}: {errore}", risultato)
    if isinstance(errore, ErroreImmagine):
        return Fallimento(Decisione.FALLISCI_SUBITO, f"{tipo}: {errore}")
    if getattr(errore, "status_code", None) in _RICHIESTA_SBAGLIATA:
        return Fallimento(Decisione.FALLISCI_SUBITO, tipo)
    return Fallimento(Decisione.RIMETTI_IN_CODA, tipo)


@dataclass(frozen=True, slots=True)
class ChiaveNaturale:
    """Catena, data e ora come stampate (senza fuso, come `receipt.data_ora`), totale.

    Con l'utente forma il vincolo di unicità del `Receipt` (SPEC §2.1).
    """

    catena: str
    data_ora: datetime
    totale: Decimal


def chiave_naturale(scontrino: Scontrino) -> ChiaveNaturale | None:
    """La chiave naturale dello scontrino estratto; `None` se manca la data o l'ora.

    Senza chiave il controllo del doppione si rimanda alla conferma: data e ora non si deducono.
    """
    if scontrino.data is None or scontrino.ora is None:
        return None
    return ChiaveNaturale(
        catena=scontrino.catena.value,
        data_ora=datetime.combine(scontrino.data, scontrino.ora),
        totale=scontrino.totale,
    )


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


def risultato_duplicata(esito: EsitoEstrazione, receipt_id: uuid.UUID) -> dict[str, Any]:
    """Il `risultato` di un'estrazione che ritrova uno scontrino già salvato dall'utente.

    Come ogni estrazione conserva estrazione grezza, modello, versione del prompt e costo; in più
    l'id del `Receipt` già presente, da cui la pagina del `Job` legge data e totale.
    """
    return risultato_estrazione(esito) | {
        CHIAVE_ESITO: EsitoBozza.DUPLICATA.value,
        CHIAVE_RECEIPT_ID: str(receipt_id),
    }


async def esegui_estrazione(
    job: JobPreso,
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
    orologio: Orologio,
) -> None:
    """Scarica l'originale, estrae e completa il `Job` con la bozza `da_confermare`.

    Un'eccezione dell'estrazione o del salvataggio non sale al worker: decide `fallimento_di`, e il
    `Job` rimesso in coda porta il costo già pagato. `CancelledError` invece sale sempre e il `Job`
    resta `running` finché il lease scade; lo stesso se il database non risponde neanche per
    rimettere in coda. La chiamata al modello non si ripete mai qui dentro. Nessun dato dello
    scontrino nei log: solo l'id del `Job` e i tipi.

    Un'esecuzione arrivata tardi (lease scaduto, `Job` liberato e rieseguito, ora non più
    `running`) non scrive nulla (la coda lo garantisce) e non elimina l'originale.
    """
    payload = job.payload or {}
    try:
        dati = await storage.scarica(payload["percorso"])
        esito = await estrai_scontrino(provider, dati)
        # Un doppione non è un errore: il lavoro è eseguito e l'esito lo dice.
        gia_salvato = await _gia_salvato(session_factory, job.user_id, esito.scontrino)
        scritto = await completa(
            session_factory,
            job,
            risultato_estrazione(esito)
            if gia_salvato is None
            else risultato_duplicata(esito, gia_salvato),
        )
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        await _registra_fallimento(
            job, errore, session_factory=session_factory, storage=storage, adesso=orologio()
        )
        return
    if not scritto:
        # Il `Job` è di un'altra esecuzione: l'originale potrebbe servirle ancora.
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    if gia_salvato is None:
        log.info("Job %s: bozza da confermare", job.id)
        return
    log.info("Job %s: scontrino già salvato (Receipt %s)", job.id, gia_salvato)
    await _elimina_originale(job, storage)


async def _gia_salvato(
    session_factory: FabbricaSessioni, user_id: uuid.UUID, scontrino: Scontrino
) -> uuid.UUID | None:
    """Il `Receipt` dell'utente con la stessa chiave naturale, se c'è. Si legge dopo la chiamata
    pagata: anche questa lettura ha un secondo tentativo."""
    chiave = chiave_naturale(scontrino)
    if chiave is None:
        return None
    return await con_secondo_tentativo(
        lambda: _receipt_con_chiave(session_factory, user_id=user_id, chiave=chiave)
    )


async def _receipt_con_chiave(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, chiave: ChiaveNaturale
) -> uuid.UUID | None:
    """L'id del `Receipt` dell'utente con quella chiave naturale, se c'è; mai di altri utenti."""
    async with session_factory() as session:
        return await session.scalar(
            select(Receipt.id).where(
                Receipt.user_id == user_id,
                Receipt.catena == chiave.catena,
                Receipt.data_ora == chiave.data_ora,
                Receipt.totale == chiave.totale,
            )
        )


async def _elimina_originale(job: JobPreso, storage: Storage) -> None:
    """Toglie l'originale di un `Job` chiuso. Se non riesce, ci pensa la pulizia: il `Job` resta
    com'è e l'errore non sale al worker."""
    percorso = (job.payload or {}).get("percorso")
    if percorso is None:
        return
    try:
        await storage.elimina(percorso)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning(
            "Job %s: originale non eliminato (%s), lo toglie la pulizia",
            job.id,
            type(errore).__name__,
        )


async def _registra_fallimento(
    job: JobPreso,
    errore: Exception,
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    adesso: datetime,
) -> None:
    fallimento = fallimento_di(errore)
    stato: StatoJob | None
    if fallimento.decisione is Decisione.FALLISCI_SUBITO:
        scritto = await fallisci(
            session_factory, job, fallimento.errore, risultato=fallimento.risultato
        )
        stato = StatoJob.FAILED if scritto else None
    else:
        stato = await rimetti_in_coda(session_factory, job, fallimento.errore, adesso=adesso)
    if stato is None:
        # Il `Job` è di un'altra esecuzione: niente da scrivere né da eliminare.
        log.warning(ESECUZIONE_TARDIVA, job.id)
        return
    log.warning(
        "Job %s: estrazione non riuscita (%s), ora %s", job.id, type(errore).__name__, stato
    )
    if stato is StatoJob.FAILED:
        await _elimina_originale(job, storage)
