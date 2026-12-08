"""Cornice delle pagine autenticate: la fascia della demo in cima e il piè di pagina.

Ogni pagina autenticata chiama `cornice` in cima, al livello della pagina (il piè di pagina è
un elemento di layout). Il login ha il suo link alla privacy, senza cornice.
"""

import uuid

from nicegui import ui

from spesometro_web.demo import fascia_demo
from spesometro_web.privacy.testi import PERCORSO_PRIVACY


def piede_di_pagina() -> None:
    with ui.footer(fixed=False).classes("bg-transparent text-sm justify-center"):
        ui.link("Privacy", PERCORSO_PRIVACY).mark("link-privacy")


def cornice(user_id: uuid.UUID) -> None:
    """Fascia «storico sintetico» (solo per la demo) e piè di pagina con il link «Privacy»."""
    fascia_demo(user_id)
    piede_di_pagina()
