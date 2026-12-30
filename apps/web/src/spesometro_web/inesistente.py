"""Pagina che non esiste e pagina non disponibile, in italiano e nella cornice (rifiniture 09).

`pagina_inesistente` la chiamano le pagine con un id (un `Job` o un volantino altrui,
inesistente o non valido), dopo la cornice; `registra_404` sostituisce la pagina 404 inglese di
NiceGUI per i percorsi sconosciuti con la stessa pagina (cornice solo con una sessione).
`pagina_non_disponibile` è per il database giù alla prima lettura.
"""

import logging

from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from nicegui import Client, ui
from nicegui.page import page
from starlette.exceptions import HTTPException as StarletteHTTPException

from spesometro_web.stile.componenti import link_azione, titolo

log = logging.getLogger(__name__)

TITOLO_INESISTENTE = "Pagina non trovata"
TESTO_INESISTENTE = "Questa pagina non esiste, o non è tra le tue."
TITOLO_NON_DISPONIBILE = "Pagina non disponibile"
TESTO_NON_DISPONIBILE = "Non riesco a leggere i dati: riprova tra poco."
TESTO_TORNA = "Torna alla home"
PERCORSO_NEL_LOG = 200  # caratteri


def _contenuto(titolo_pagina: str, testo: str, marker: str) -> None:
    titolo(titolo_pagina).mark(marker)
    ui.label(testo).classes("sc-prosa")
    link_azione(TESTO_TORNA, lambda: ui.navigate.to("/")).mark("torna-home")


def pagina_inesistente() -> None:
    """404 nella pagina corrente (la cornice l'ha già disegnata chi chiama)."""
    ui.context.client.status_code = 404
    _contenuto(TITOLO_INESISTENTE, TESTO_INESISTENTE, "pagina-inesistente")


def pagina_non_disponibile() -> None:
    """Il database non risponde alla prima lettura: un messaggio, come le altre pagine (200)."""
    _contenuto(TITOLO_NON_DISPONIBILE, TESTO_NON_DISPONIBILE, "pagina-non-disponibile")


def _cornice_se_c_e_sessione() -> None:
    # Import qui: la cornice importa le pagine della sessione, non il contrario.
    from spesometro_web.cornice import cornice
    from spesometro_web.sessione import utente_corrente_id

    try:
        user_id = utente_corrente_id()
    except (RuntimeError, AssertionError, KeyError):
        return
    if user_id is not None:
        cornice(user_id)


def registra_404(app: FastAPI) -> None:
    """La pagina 404 italiana per i percorsi sconosciuti dell'app NiceGUI. Gli endpoint che non
    sono pagine (API, `/health`) restano col 404 JSON, come fa NiceGUI."""

    async def gestisci(request: Request, eccezione: Exception) -> Response:
        endpoint = request.scope.get("endpoint")
        if (
            endpoint is not None
            and endpoint is not app
            and not request.scope.get("nicegui_page_path")
            and isinstance(eccezione, StarletteHTTPException)
        ):
            return await http_exception_handler(request, eccezione)
        # Il percorso lo sceglie chi chiama: `%r` tiene la riga di log una sola.
        log.warning("Pagina non trovata: %r", request.url.path[:PERCORSO_NEL_LOG])
        with Client(page(""), request=request) as client:
            _cornice_se_c_e_sessione()
            _contenuto(TITOLO_INESISTENTE, TESTO_INESISTENTE, "pagina-inesistente")
        return client.build_response(request, 404)

    app.exception_handlers[404] = gestisci
