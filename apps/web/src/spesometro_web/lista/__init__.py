"""Lista ottimizzata con approvazione: grafo LangGraph, servizio per le pagine, pagine."""

from spesometro_web.lista import pagina
from spesometro_web.lista.servizio import ServizioLista
from spesometro_web.orologio import Orologio

__all__ = ["ServizioLista", "registra_pagine"]


def registra_pagine(*, servizio: ServizioLista, orologio: Orologio) -> None:
    pagina.registra(servizio=servizio, orologio=orologio)
