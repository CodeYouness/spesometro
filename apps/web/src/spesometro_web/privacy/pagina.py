"""Pagina `/privacy`: pubblica (in `PERCORSI_PUBBLICI`), stessa grafica delle altre pagine.

Titolare e contatto da `PRIVACY_TITOLARE` e `PRIVACY_CONTATTO` (facoltative): se mancano la
pagina dice «da configurare» e all'avvio un `log.warning`; l'app parte comunque. I testi stanno
in `testi.py`.
"""

import logging

from nicegui import ui

from spesometro_web.privacy.testi import (
    INTRO,
    NOTA_TRASFERIMENTI,
    PERCORSO_PRIVACY,
    SEZIONI,
    SUB_PROCESSOR,
    TITOLO,
    TITOLO_SUB_PROCESSOR,
    testo_contatto,
    testo_titolare,
)
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo as titolo_pagina

log = logging.getLogger(__name__)


def registra(*, titolare: str | None, contatto: str | None) -> None:
    if not titolare or not contatto:
        log.warning("Pagina /privacy: PRIVACY_TITOLARE o PRIVACY_CONTATTO non impostate")

    @ui.page(PERCORSO_PRIVACY)
    def privacy() -> None:
        # Pubblica; da loggati con la cornice e il menu (rifiniture 09).
        user_id = utente_corrente_id()
        if user_id is not None:
            # Import qui: la cornice importa i testi di questo pacchetto.
            from spesometro_web.cornice import cornice

            cornice(user_id)
        titolo_pagina(TITOLO)
        # Righe di lettura sotto gli 80 caratteri.
        with ui.column().classes("sc-prosa gap-3"):
            ui.label(INTRO)
            ui.label(testo_titolare(titolare)).mark("privacy-titolare")
            ui.label(testo_contatto(contatto)).mark("privacy-contatto")
            for sezione in SEZIONI:
                ui.label(sezione.titolo).classes("text-lg")
                for paragrafo in sezione.paragrafi:
                    ui.label(paragrafo)
            ui.label(TITOLO_SUB_PROCESSOR).classes("text-lg")
            with ui.column().mark("sub-processor"):
                for fornitore in SUB_PROCESSOR:
                    with ui.row().classes("items-baseline gap-2"):
                        ui.label(f"{fornitore.nome}: {fornitore.ruolo}, {fornitore.sede}.")
                        ui.link("DPA", fornitore.dpa, new_tab=True).mark(
                            f"dpa-{fornitore.nome.split()[0].lower()}"
                        )
            ui.label(NOTA_TRASFERIMENTI)
        if user_id is None:
            ui.link("Accedi", "/login").mark("link-login")
