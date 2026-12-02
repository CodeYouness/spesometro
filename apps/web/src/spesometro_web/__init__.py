"""UI NiceGUI di Spesometro."""

from fastapi import FastAPI
from nicegui import app as nicegui_app
from nicegui import ui
from spesometro_db.coda import FabbricaSessioni

from spesometro_web import revisione, salvataggio
from spesometro_web.middleware import AuthMiddleware
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.pagine import FunzioneAccesso, registra_pagine
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.letture import LetturaBozzeAperte, lettura_bozze_aperte
from spesometro_web.storage import Storage

__all__ = ["crea_worker", "mount_ui"]


def mount_ui(
    app: FastAPI,
    *,
    storage_secret: str,
    accedi: FunzioneAccesso,
    session_factory: FabbricaSessioni,
    storage: Storage,
    orologio: Orologio = orologio_utc,
    caricamento_acceso: bool = True,
    bozze_aperte: LetturaBozzeAperte | None = None,
) -> None:
    """Monta la UI sull'app FastAPI: un solo processo, un solo worker (SPEC §7).

    `session_factory` è quella dell'unico engine dell'app; `storage` il client del bucket;
    `caricamento_acceso` il kill switch dell'upload (`CARICAMENTO_SCONTRINI`).
    `bozze_aperte` è la lettura dell'elenco nella home: di default quella vera dal database con
    `session_factory`; i test senza database ne passano una finta.
    """
    registra_pagine(
        accedi=accedi,
        orologio=orologio,
        bozze_aperte=bozze_aperte or lettura_bozze_aperte(session_factory),
    )
    salvataggio.registra_pagine(
        session_factory=session_factory,
        storage=storage,
        orologio=orologio,
        caricamento_acceso=caricamento_acceso,
    )
    revisione.registra_pagine(session_factory=session_factory)
    # Prima di `run_with`: così SessionMiddleware di NiceGUI è più esterno e
    # `app.storage.user` funziona dentro il middleware.
    nicegui_app.add_middleware(AuthMiddleware, orologio=orologio)
    ui.run_with(
        app,
        mount_path="/",
        storage_secret=storage_secret,
        title="Spesometro",
        language="it",
    )
