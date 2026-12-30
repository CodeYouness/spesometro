"""Salvataggio dei volantini: pagine della feature ed esecutori dei suoi `Job`.

Le pagine ricevono da `mount_ui` session factory, Storage del bucket `flyers` e orologio; gli
esecutori li aggancia `crea_worker`.
"""

import asyncio
from functools import partial

from spesometro_core.provider.base import Provider
from spesometro_core.provider.chat import Incorporatore
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.embedding import TIPO_EMBEDDING_OFFERTE
from spesometro_db.volantini import (
    TIPO_MATCHING_OFFERTE_VALIDE,
    TIPO_MATCHING_VOLANTINO,
    TIPO_PAGINA,
    TIPO_PREPARAZIONE,
)

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.worker import Chiusura, Esecutore
from spesometro_web.storage import Storage
from spesometro_web.volantini import (
    pagina_caricamento,
    pagina_offerte,
    pagina_preparazione,
    pagina_volantini,
    pagina_volantino,
)
from spesometro_web.volantini.embedding import esegui_embedding_offerte
from spesometro_web.volantini.esecuzione import (
    chiudi_pagina_interrotta,
    esegui_pagina,
    esegui_preparazione,
)
from spesometro_web.volantini.matching import (
    esegui_matching_offerte_valide,
    esegui_matching_volantino,
)
from spesometro_web.volantini.pagina_caricamento import PERCORSO_CARICAMENTO_VOLANTINI

__all__ = ["PERCORSO_CARICAMENTO_VOLANTINI", "chiusure", "esecutori", "registra_pagine"]


def registra_pagine(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    orologio: Orologio,
    posti: asyncio.Semaphore,
    caricamento_acceso: bool = True,
) -> None:
    """Caricamento, preparazione e volantino. `caricamento_acceso` è il kill switch
    `CARICAMENTO_VOLANTINI`: lo leggono la pagina di caricamento e quella del volantino.
    `posti`: quelli del processo (`limiti_file`)."""
    # Prima i percorsi fissi (`/volantini`, `/volantini/carica`), poi quelli con l'id.
    pagina_volantini.registra(session_factory=session_factory)
    pagina_caricamento.registra(
        session_factory=session_factory,
        storage=storage,
        posti=posti,
        caricamento_acceso=caricamento_acceso,
        orologio=orologio,
    )
    pagina_preparazione.registra(
        session_factory=session_factory, storage=storage, orologio=orologio
    )
    pagina_volantino.registra(
        session_factory=session_factory,
        storage=storage,
        orologio=orologio,
        caricamento_acceso=caricamento_acceso,
    )
    pagina_offerte.registra(session_factory=session_factory, orologio=orologio)


def esecutori(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    provider: Provider,
    provider_testo: Provider | None,
    orologio: Orologio,
    incorporatore: Incorporatore | None = None,
) -> dict[str, Esecutore]:
    """Gli esecutori dei `Job` dei volantini; `provider` è quello di visione, `provider_testo`
    quello di testo per la zona grigia dell'abbinamento (senza, quelle offerte restano non
    mappate: alias e trigrammi lavorano comunque). `incorporatore` (Mistral, ADR 0031) calcola
    gli embedding delle offerte; senza, nessun embedding e nessun `Job` `embedding_offerte`
    preso."""
    dipendenze = {
        "session_factory": session_factory,
        "storage": storage,
        "provider": provider,
        "orologio": orologio,
    }
    return {
        TIPO_PREPARAZIONE: partial(esegui_preparazione, **dipendenze),
        TIPO_PAGINA: partial(esegui_pagina, **dipendenze),
        TIPO_MATCHING_VOLANTINO: partial(
            esegui_matching_volantino,
            session_factory=session_factory,
            provider=provider_testo,
            orologio=orologio,
            incorporatore=incorporatore,
        ),
        TIPO_MATCHING_OFFERTE_VALIDE: partial(
            esegui_matching_offerte_valide,
            session_factory=session_factory,
            provider=provider_testo,
            orologio=orologio,
        ),
    } | (
        {}
        if incorporatore is None
        else {
            TIPO_EMBEDDING_OFFERTE: partial(
                esegui_embedding_offerte,
                session_factory=session_factory,
                incorporatore=incorporatore,
                orologio=orologio,
            )
        }
    )


def chiusure(*, session_factory: FabbricaSessioni, orologio: Orologio) -> dict[str, Chiusura]:
    """Come si chiudono i `Job` dei volantini interrotti a tentativi esauriti: una pagina può
    essere l'ultima aperta del volantino, e allora serve il matching di fine volantino."""
    return {
        TIPO_PAGINA: partial(
            chiudi_pagina_interrotta, session_factory=session_factory, orologio=orologio
        )
    }
