"""Salvataggio scontrino: le pagine della feature, dietro il login esistente.

Ricevono da `mount_ui` le dipendenze: session factory (l'unico engine dell'app), Storage e
orologio. I ticket successivi aggiungono pagine qui, senza toccare il montaggio.
"""

from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio import pagina_caricamento, pagina_job
from spesometro_web.storage import Storage


def registra_pagine(
    *, session_factory: FabbricaSessioni, storage: Storage, orologio: Orologio
) -> None:
    """Caricamento e pagina del `Job`. `orologio` è per le pagine dei ticket successivi."""
    pagina_caricamento.registra(session_factory=session_factory, storage=storage)
    pagina_job.registra(session_factory=session_factory)
