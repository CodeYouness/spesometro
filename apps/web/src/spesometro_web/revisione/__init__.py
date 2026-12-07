"""Coda di revisione: la pagina, dietro il login, con ciò che il matching ha deciso da solo.

`mount_ui` la registra con `registra_pagine`, passando la session factory dell'unico engine.
`PERCORSO_REVISIONE` è il link che la home (ticket 18) usa.
"""

from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.revisione import pagina
from spesometro_web.revisione.pagina import PERCORSO_REVISIONE

__all__ = ["PERCORSO_REVISIONE", "registra_pagine"]


def registra_pagine(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    pagina.registra(session_factory=session_factory, orologio=orologio)
