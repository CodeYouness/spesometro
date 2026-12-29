"""Pagina `/volantini/carica`: un PDF o le immagini delle pagine, fino al `Job` di preparazione.

Prima dello Storage: i file passano da `accetta` (formato dal contenuto, limiti) e dal doppione
per impronta (`cerca_doppione`): con il volantino già salvato il caricamento è respinto con
catena e validità, con una preparazione aperta si riapre quella. Con il caricamento spento
(`CARICAMENTO_VOLANTINI`) la pagina lo dice e non accoda nulla; i `Job` in coda proseguono.
Senza doppione, prima dello Storage, i guardrail (ADR 0030): oltre un limite il messaggio dice
quale, e nulla va nello Storage né in coda.
Con lo Storage o il database giù: «riprova», nessun dato nel messaggio.
"""

import asyncio
import logging

from nicegui import events, ui
from spesometro_core.guardrail import NUOVO_VOLANTINO, messaggio_rifiuto
from spesometro_db.coda import FabbricaSessioni
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.guardrail import verifica_ammissione
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo as titolo_pagina
from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import (
    PDF_MASSIMO_BYTE,
    FileCaricato,
    GiaSalvato,
    PreparazioneGiaAperta,
    Rifiuto,
    accetta,
    carica_volantino,
    cerca_doppione,
)
from spesometro_web.volantini.testi import nome_catena, testo_validita

log = logging.getLogger(__name__)

PERCORSO_CARICAMENTO_VOLANTINI = "/volantini/carica"
PREFISSO_PREPARAZIONE = "/volantini/preparazione/"
MESSAGGIO_SPENTO = "Caricamento dei volantini momentaneamente non disponibile."
MESSAGGIO_ERRORE = "Caricamento non riuscito, riprova."


def percorso_preparazione(job_id: object) -> str:
    return f"{PREFISSO_PREPARAZIONE}{job_id}"


def messaggio_gia_salvato(trovato: GiaSalvato) -> str:
    v = trovato.volantino
    return (
        f"Volantino già caricato: {nome_catena(v.catena)}, "
        f"{testo_validita(v.validita_da, v.validita_a)}."
    )


def registra(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    caricamento_acceso: bool = True,
    orologio: Orologio = orologio_utc,
) -> None:
    @ui.page(PERCORSO_CARICAMENTO_VOLANTINI)
    def caricamento() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        def mostra(messaggio: str) -> None:
            uploader.reset()
            esito.set_text(messaggio)
            esito.set_visibility(True)

        async def caricati(evento: events.MultiUploadEventArguments) -> None:
            if not caricamento_acceso:
                return
            file = [FileCaricato(f.name, await f.read()) for f in evento.files]
            volantino = accetta(file)
            if isinstance(volantino, Rifiuto):
                mostra(volantino.messaggio)
                return
            try:
                trovato = await cerca_doppione(
                    session_factory, user_id=user_id, impronta=volantino.impronta
                )
                rifiutato = (
                    None
                    if trovato is not None
                    else await verifica_ammissione(
                        session_factory,
                        user_id=user_id,
                        richiesta=NUOVO_VOLANTINO,
                        adesso=orologio(),
                    )
                )
                nuovo = (
                    None
                    if trovato is not None or rifiutato is not None
                    else await carica_volantino(
                        session_factory, storage, user_id=user_id, volantino=volantino
                    )
                )
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning("Caricamento del volantino non riuscito: %s", type(errore).__name__)
                mostra(MESSAGGIO_ERRORE)
                return
            if rifiutato is not None:
                mostra(messaggio_rifiuto(rifiutato))
                return
            match trovato:
                case GiaSalvato():
                    mostra(messaggio_gia_salvato(trovato))
                case PreparazioneGiaAperta(job_id):
                    ui.navigate.to(percorso_preparazione(job_id))
            if nuovo is not None:
                ui.navigate.to(percorso_preparazione(nuovo))

        titolo_pagina("Carica un volantino")
        if not caricamento_acceso:
            ui.label(MESSAGGIO_SPENTO).mark("caricamento-spento")
        uploader = (
            ui.upload(
                label="PDF del volantino (fino a 25 MB) o immagini delle pagine (fino a 5 MB)",
                multiple=True,
                auto_upload=True,
                max_file_size=PDF_MASSIMO_BYTE,
                on_multi_upload=caricati,
                on_rejected=lambda: mostra(Rifiuto.PDF_TROPPO_GRANDE.messaggio),
            )
            # Tutti i file scelti in una sola richiesta: un volantino è l'insieme delle pagine.
            .props("batch accept=.pdf,image/jpeg,image/png,image/webp")
            .mark("caricamento-volantino")
        )
        uploader.set_enabled(caricamento_acceso)
        esito = ui.label("").mark("esito-caricamento")
        esito.set_visibility(False)
        return None
