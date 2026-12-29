"""Pagina `/volantini/carica`: un PDF o le immagini delle pagine, fino al `Job` di preparazione.

Prima dello Storage: i file passano da `accetta` (formato dal contenuto, limiti) e dal doppione
per impronta (`cerca_doppione`): con il volantino già salvato il caricamento è respinto con
catena e validità, con una preparazione aperta si riapre quella. Con il caricamento spento
(`CARICAMENTO_VOLANTINI`) la pagina lo dice e non accoda nulla; i `Job` in coda proseguono.
Senza doppione, prima dello Storage, i guardrail (ADR 0030): oltre un limite il messaggio dice
quale, e nulla va nello Storage né in coda.
Con lo Storage o il database giù: «riprova», nessun dato nel messaggio.

Un file respinto dal browser o dal server (413, 401) arriva come evento del componente, senza un
motivo di cui fidarsi: un solo messaggio con tutti i limiti. I file si leggono in uno dei `posti`
del processo, gli stessi degli scontrini: gli altri caricamenti aspettano (ADR 0044).
"""

import asyncio
import logging

from nicegui import events, ui
from spesometro_core.guardrail import NUOVO_VOLANTINO, messaggio_rifiuto
from spesometro_core.testata_volantino import PAGINE_MASSIME
from spesometro_db.coda import FabbricaSessioni
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.guardrail import verifica_ammissione
from spesometro_web.limiti_file import in_mb
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo as titolo_pagina
from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import (
    CARICAMENTO_MASSIMO_BYTE,
    IMMAGINE_MASSIMA_BYTE,
    PDF_MASSIMO_BYTE,
    GiaSalvato,
    PreparazioneGiaAperta,
    Rifiuto,
    carica_volantino,
    cerca_doppione,
    leggi_volantino,
)
from spesometro_web.volantini.testi import nome_catena, testo_validita

log = logging.getLogger(__name__)

PERCORSO_CARICAMENTO_VOLANTINI = "/volantini/carica"
PREFISSO_PREPARAZIONE = "/volantini/preparazione/"
MESSAGGIO_SPENTO = "Caricamento dei volantini momentaneamente non disponibile."
MESSAGGIO_ERRORE = "Caricamento non riuscito, riprova."
LIMITI_DEI_FILE = (
    f"un PDF fino a {in_mb(PDF_MASSIMO_BYTE)}, oppure fino a {PAGINE_MASSIME} immagini JPEG, PNG o "
    f"WEBP da {in_mb(IMMAGINE_MASSIMA_BYTE)} l'una, {in_mb(CARICAMENTO_MASSIMO_BYTE)} in tutto"
)
MESSAGGIO_FILE_RESPINTI = f"File non accettati: serve {LIMITI_DEI_FILE}."
MESSAGGIO_INVIO_FALLITO = (
    f"I file non sono arrivati. Serve {LIMITI_DEI_FILE}. Se i file vanno bene, ricarica la pagina "
    "e riprova: la sessione potrebbe essere scaduta."
)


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
    posti: asyncio.Semaphore,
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
            async with posti:
                await leggi_e_accoda(evento)

        async def leggi_e_accoda(evento: events.MultiUploadEventArguments) -> None:
            volantino = await leggi_volantino(evento.files)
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
                label=f"PDF del volantino (fino a {in_mb(PDF_MASSIMO_BYTE)}) o immagini delle "
                f"pagine (fino a {in_mb(IMMAGINE_MASSIMA_BYTE)} l'una, "
                f"{in_mb(CARICAMENTO_MASSIMO_BYTE)} in tutto)",
                multiple=True,
                auto_upload=True,
                # Limiti del browser, per non spedire file inutili: decide `leggi_volantino`.
                max_file_size=PDF_MASSIMO_BYTE,
                max_total_size=CARICAMENTO_MASSIMO_BYTE,
                max_files=PAGINE_MASSIME,
                on_multi_upload=caricati,
                on_rejected=lambda: mostra(MESSAGGIO_FILE_RESPINTI),
            )
            # Tutti i file scelti in una sola richiesta: un volantino è l'insieme delle pagine.
            .props("batch accept=.pdf,image/jpeg,image/png,image/webp")
            .on("failed", lambda: mostra(MESSAGGIO_INVIO_FALLITO), args=[])
            .mark("caricamento-volantino")
        )
        uploader.set_enabled(caricamento_acceso)
        esito = ui.label("").mark("esito-caricamento")
        esito.set_visibility(False)
        return None
