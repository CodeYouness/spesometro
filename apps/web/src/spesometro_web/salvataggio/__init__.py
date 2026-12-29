"""Salvataggio scontrino: le pagine della feature, dietro il login esistente, e il worker.

Le pagine ricevono da `mount_ui` le dipendenze: session factory (l'unico engine dell'app),
Storage e orologio. I ticket successivi aggiungono pagine qui, senza toccare il montaggio.
Il worker lo crea il ciclo di vita dell'app con `crea_worker`.
"""

import asyncio
import logging
import uuid
from datetime import date, datetime
from functools import partial

from spesometro_core.provider.base import Provider
from spesometro_core.provider.chat import Incorporatore
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.connettore import pulisci_connettore
from spesometro_db.pulizie import azzera_embedding_scaduti
from spesometro_db.sessioni import pulisci_sessioni
from spesometro_db.volantini import TIPO_MATCHING_VOLANTINO, TIPO_PAGINA, TIPO_PREPARAZIONE

from spesometro_web.catalogo_comune import consegna_catalogo
from spesometro_web.guardrail import LetturaAllarme
from spesometro_web.matching import TIPO_MATCHING, esegui_matching
from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo_notturno import (
    TIPO_RICALCOLO_MAGAZZINO,
    esegui_ricalcolo_magazzino,
    pianifica_ricalcoli_notturni,
)
from spesometro_web.salvataggio import (
    pagina_caricamento,
    pagina_elenco,
    pagina_job,
    pagina_riepilogo,
)
from spesometro_web.salvataggio.esecuzione import TIPO_ESTRAZIONE, esegui_estrazione
from spesometro_web.salvataggio.foto import Ricezione
from spesometro_web.salvataggio.pulizie import esegui_pulizie
from spesometro_web.salvataggio.worker import Esecutore, Worker
from spesometro_web.sessione import DURATA_SESSIONE
from spesometro_web.spesa_modelli import IncorporatoreContato, ProviderContato
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

# Ordine della coda (rifiniture 04): lo scontrino dal vivo non aspetta un volantino da 30
# pagine. Prima l'estrazione e il matching dello scontrino, poi la preparazione del volantino e
# il ricalcolo; dopo le pagine e il matching del volantino; gli altri tipi in fondo. A parità FIFO.
PRIORITA_JOB = (
    TIPO_ESTRAZIONE,
    TIPO_MATCHING,
    TIPO_PREPARAZIONE,
    TIPO_RICALCOLO_MAGAZZINO,
    TIPO_PAGINA,
    TIPO_MATCHING_VOLANTINO,
)


def registra_pagine(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    orologio: Orologio,
    ricevi: Ricezione,
    caricamento_acceso: bool = True,
) -> None:
    """Caricamento, «I tuoi scontrini», pagina del `Job` e riepilogo. `ricevi`: la ricezione
    dell'app (`foto.ricezione`), la stessa della barra in basso.

    `caricamento_acceso` (kill switch `CARICAMENTO_SCONTRINI`) arriva solo alle pagine coi
    tasti della foto: il worker non lo legge.
    """
    pagina_caricamento.registra(ricevi=ricevi, caricamento_acceso=caricamento_acceso)
    pagina_elenco.registra(
        session_factory=session_factory,
        orologio=orologio,
        ricevi=ricevi,
        caricamento_acceso=caricamento_acceso,
    )
    pagina_job.registra(session_factory=session_factory, storage=storage, orologio=orologio)
    pagina_riepilogo.registra(session_factory=session_factory, orologio=orologio)


def crea_worker(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
    orologio: Orologio,
    provider_testo: Provider | None = None,
    storage_volantini: Storage | None = None,
    incorporatore: Incorporatore | None = None,
    catalogo_user_id: uuid.UUID | None = None,
    demo_user_id: uuid.UUID | None = None,
) -> Worker:
    """Il worker con un esecutore per ogni tipo di `Job` che sa eseguire.

    `provider` è quello di visione (`VISION_PROVIDER`), per l'estrazione; `provider_testo`
    quello di testo (`TEXT_PROVIDER`), per il matching delle righe. Senza `provider_testo` il
    worker non prende i `Job` di matching, che restano in coda (i test della sola estrazione);
    l'app lo passa sempre.

    Un nuovo tipo di `Job` si aggancia con una voce in `esecutori`. Il worker fa anche le
    pulizie (bozze scadute, originali rimasti): all'avvio e poi ogni ora; e ogni giorno dopo le
    3 ora italiana accoda il ricalcolo notturno del magazzino, un `Job` per utente, che esegue
    lui stesso (ADR 0029 punto 6).

    `storage_volantini` è il client del bucket `flyers`: senza, il worker non prende i `Job`
    dei volantini (i test dei soli scontrini); l'app lo passa sempre.

    `incorporatore` (Mistral, ADR 0031): gli embedding delle offerte, a fine `matching_volantino`
    e nei `Job` `embedding_offerte`, che la pianificazione notturna accoda dopo i ricalcoli.
    Senza (`MISTRAL_API_KEY` mancante) nessun embedding e nessun `Job` accodato.

    `catalogo_user_id` (ADR 0039): l'account del catalogo comune; con lui la passata oraria
    consegna i suoi volantini agli altri account, demo esclusa. `None`, catalogo spento.
    """
    provider = ProviderContato(provider)
    if provider_testo is not None:
        provider_testo = ProviderContato(provider_testo)
    if incorporatore is not None:
        incorporatore = IncorporatoreContato(incorporatore)
    esecutori: dict[str, Esecutore] = {
        TIPO_ESTRAZIONE: partial(
            esegui_estrazione,
            session_factory=session_factory,
            storage=storage,
            provider=provider,
            orologio=orologio,
        ),
        TIPO_RICALCOLO_MAGAZZINO: partial(
            esegui_ricalcolo_magazzino, session_factory=session_factory, orologio=orologio
        ),
    }
    if provider_testo is not None:
        esecutori[TIPO_MATCHING] = partial(
            esegui_matching,
            session_factory=session_factory,
            provider=provider_testo,
            orologio=orologio,
        )
    if storage_volantini is not None:
        # Import qui: il pacchetto dei volantini importa il worker da questo pacchetto.
        from spesometro_web import volantini

        esecutori |= volantini.esecutori(
            session_factory=session_factory,
            storage=storage_volantini,
            provider=provider,
            provider_testo=provider_testo,
            orologio=orologio,
            incorporatore=incorporatore,
        )
        chiusure = volantini.chiusure(session_factory=session_factory, orologio=orologio)
    else:
        chiusure = {}
    return Worker(
        session_factory=session_factory,
        esecutori=esecutori,
        orologio=orologio,
        chiusure=chiusure,
        priorita=PRIORITA_JOB,
        allarme=LetturaAllarme(session_factory, orologio),
        pulizie=partial(
            _pulizie,
            session_factory=session_factory,
            storage=storage,
            storage_volantini=storage_volantini,
            catalogo_user_id=catalogo_user_id,
            demo_user_id=demo_user_id,
        ),
        pianificazione=partial(
            _pianificazione,
            session_factory=session_factory,
            con_embedding=incorporatore is not None and storage_volantini is not None,
        ),
    )


async def _pianificazione(
    *, session_factory: FabbricaSessioni, con_embedding: bool, giorno: date
) -> None:
    """Il lavoro notturno: i ricalcoli del magazzino, poi (se il worker sa eseguirli) i `Job`
    di embedding delle offerte valide senza. Tutte e due idempotenti: dopo un errore la
    pianificazione si ripete intera al giro dopo."""
    await pianifica_ricalcoli_notturni(session_factory=session_factory, giorno=giorno)
    if con_embedding:
        from spesometro_web.volantini.embedding import pianifica_embedding_notturni

        await pianifica_embedding_notturni(session_factory=session_factory, giorno=giorno)


async def _pulizie(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    storage_volantini: Storage | None,
    adesso: datetime,
    catalogo_user_id: uuid.UUID | None = None,
    demo_user_id: uuid.UUID | None = None,
) -> None:
    """La passata oraria: scontrini, connettore, sessioni scadute, embedding delle offerte
    scadute, catalogo comune se è acceso, poi volantini: l'abbinamento dei volantini finiti che
    non ne hanno mai avuto uno (`recupera_abbinamenti`), poi scadenze e file. Un errore in un
    passo non salta i successivi (`CancelledError` sale)."""
    try:
        await esegui_pulizie(session_factory=session_factory, storage=storage, adesso=adesso)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Pulizie degli scontrini non riuscite: %s", type(errore).__name__)
    try:
        await pulisci_connettore(session_factory, adesso=adesso)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Pulizia del connettore non riuscita: %s", type(errore).__name__)
    try:
        await pulisci_sessioni(session_factory, login_fino_a=adesso - DURATA_SESSIONE)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Pulizia delle sessioni non riuscita: %s", type(errore).__name__)
    try:
        azzerati = await azzera_embedding_scaduti(session_factory, oggi=oggi_in_italia(adesso))
        if azzerati:
            log.info("Offerte scadute: %s embedding azzerati", azzerati)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Pulizia degli embedding non riuscita: %s", type(errore).__name__)
    if catalogo_user_id is not None:
        try:
            await consegna_catalogo(
                session_factory,
                catalogo_user_id=catalogo_user_id,
                demo_user_id=demo_user_id,
                adesso=adesso,
            )
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Consegna del catalogo non riuscita: %s", type(errore).__name__)
    if storage_volantini is not None:
        from spesometro_web.volantini.pulizie import (
            esegui_pulizie_volantini,
            recupera_abbinamenti,
        )

        try:
            await recupera_abbinamenti(
                session_factory,
                adesso=adesso,
                esclusi=() if demo_user_id is None else (demo_user_id,),
            )
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Recupero degli abbinamenti non riuscito: %s", type(errore).__name__)
        await esegui_pulizie_volantini(
            session_factory=session_factory, storage=storage_volantini, adesso=adesso
        )
