"""Pagina `/volantini`: i volantini dell'utente con catena, insegna, validità, stato e offerte.

Selettori per i test: `elenco-volantini`, `volantino-<id>`, `volantini-vuoti`,
`volantini-non-disponibili`, `link-carica-volantino`.
"""

import logging

from nicegui import ui
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import VolantinoLetto, volantini_dell_utente
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.demo import fascia_demo
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.volantini.pagina_caricamento import PERCORSO_CARICAMENTO_VOLANTINI
from spesometro_web.volantini.pagina_preparazione import percorso_volantino
from spesometro_web.volantini.pagina_volantino import PERCORSO_VOLANTINI, stato_di
from spesometro_web.volantini.testi import nome_catena, testo_stato, testo_validita

log = logging.getLogger(__name__)

TESTO_VUOTI = "Nessun volantino salvato."
TESTO_NON_DISPONIBILI = "Volantini non disponibili: riprova tra poco."


def testo_volantino(volantino: VolantinoLetto) -> str:
    """«Lidl — insegna, dal … al …: Completato, 42 offerte»."""
    titolo = nome_catena(volantino.catena)
    if volantino.insegna:
        titolo += f" — {volantino.insegna}"
    stato = testo_stato(stato_di(volantino), volantino.pagine.fallite)
    offerte = "1 offerta" if volantino.offerte == 1 else f"{volantino.offerte} offerte"
    validita = testo_validita(volantino.validita_da, volantino.validita_a)
    return f"{titolo}, {validita}: {stato}, {offerte}"


def registra(*, session_factory: FabbricaSessioni) -> None:
    @ui.page(PERCORSO_VOLANTINI)
    async def pagina_volantini() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        fascia_demo(user_id)
        ui.label("Volantini").classes("text-2xl")
        with ui.row():
            ui.link("Home", "/").mark("link-home")
            ui.link("Carica un volantino", PERCORSO_CARICAMENTO_VOLANTINI).mark(
                "link-carica-volantino"
            )
            ui.link("Offerte", "/offerte").mark("link-offerte")
        try:
            volantini = await volantini_dell_utente(session_factory, user_id=user_id)
        except (SQLAlchemyError, OSError) as errore:
            log.warning("Volantini non letti: %s", type(errore).__name__)
            ui.label(TESTO_NON_DISPONIBILI).mark("volantini-non-disponibili")
            return None
        if not volantini:
            ui.label(TESTO_VUOTI).mark("volantini-vuoti")
            return None
        with ui.column().mark("elenco-volantini"):
            for volantino in volantini:
                ui.link(testo_volantino(volantino), percorso_volantino(volantino.id)).mark(
                    f"volantino-{volantino.id}"
                )
        return None
