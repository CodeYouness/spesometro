"""Magazzino e lista: le pagine, dietro il login, con la scorta stimata dei gruppi comprati.

`mount_ui` le registra con `registra_pagine`, passando la session factory dell'unico engine e
l'orologio dell'app (oggi = `oggi_in_italia(orologio())`, mai `date.today()`). I percorsi sono i
link della home.
"""

from spesometro_db.coda import FabbricaSessioni

from spesometro_web.magazzino import pagina_lista, pagina_magazzino
from spesometro_web.magazzino.pagina_lista import PERCORSO_LISTA
from spesometro_web.magazzino.pagina_magazzino import PERCORSO_MAGAZZINO
from spesometro_web.orologio import Orologio

__all__ = ["PERCORSO_LISTA", "PERCORSO_MAGAZZINO", "registra_pagine"]


def registra_pagine(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    pagina_magazzino.registra(session_factory=session_factory, orologio=orologio)
    pagina_lista.registra(session_factory=session_factory, orologio=orologio)
