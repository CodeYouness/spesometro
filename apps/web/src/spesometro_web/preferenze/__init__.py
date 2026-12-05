"""Preferenze della lista ottimizzata: la pagina `/preferenze`, dietro il login.

`mount_ui` la registra con `registra_pagine`, passando la session factory dell'unico engine e
l'orologio dell'app (per la catena abituale dedotta). Il percorso è un link della home e di
`/lista`.
"""

from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.preferenze import pagina
from spesometro_web.preferenze.pagina import PERCORSO_PREFERENZE

__all__ = ["PERCORSO_PREFERENZE", "registra_pagine"]


def registra_pagine(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    pagina.registra(session_factory=session_factory, orologio=orologio)
