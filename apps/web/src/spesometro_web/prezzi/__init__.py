"""«I tuoi prezzi»: la pagina, dietro il login, con l'indice dei prezzi personale (ADR 0043)."""

from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.prezzi import pagina
from spesometro_web.prezzi.pagina import PERCORSO_PREZZI

__all__ = ["PERCORSO_PREZZI", "registra_pagine"]


def registra_pagine(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    pagina.registra(session_factory=session_factory, orologio=orologio)
