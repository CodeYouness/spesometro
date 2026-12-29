"""Pagina di caricamento: si sceglie la foto o lo screenshot e si arriva alla pagina del `Job`.

Prima di toccare lo Storage il file passa dalla validazione (`motivo_rifiuto`): un file respinto
non lascia nulla nello Storage né in coda. Poi il doppione per impronta (`cerca_doppione`): con
lo scontrino già salvato il file è respinto con data e totale; con una bozza aperta si va alla
pagina del suo `Job`; in entrambi i casi niente Storage né `Job` nuovo. Con il caricamento
spento (`CARICAMENTO_SCONTRINI`) la pagina lo dice e non accoda nulla; il worker non lo legge,
i `Job` in coda proseguono. Senza doppione, prima dello Storage, i guardrail (ADR 0030): oltre
un limite il messaggio dice quale, e nulla va nello Storage né in coda. Con lo Storage o il
database giù la pagina dice di riprovare e azzera l'uploader, senza dati nel messaggio.

La dimensione si controlla prima di leggere il file. Un file respinto dal browser o dal server
(413, 401) arriva come evento del componente: un messaggio con tutti i limiti. I file
si leggono in uno dei `posti` del processo, gli stessi dei volantini (ADR 0044).
"""

import asyncio
import logging

from nicegui import events, ui
from spesometro_core.guardrail import NUOVO_SCONTRINO, messaggio_rifiuto
from spesometro_db.coda import FabbricaSessioni
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.guardrail import verifica_ammissione
from spesometro_web.limiti_file import in_mb
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.salvataggio.caricamento import (
    DIMENSIONE_MASSIMA_BYTE,
    BozzaGiaAperta,
    GiaSalvato,
    Rifiuto,
    carica_scontrino,
    cerca_doppione,
    motivo_rifiuto,
)
from spesometro_web.salvataggio.letture import ScontrinoSalvato
from spesometro_web.salvataggio.pagina_job import percorso_job
from spesometro_web.salvataggio.vista_bozza import euro
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo as titolo_pagina
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

PERCORSO_CARICAMENTO = "/scontrini/carica"
MESSAGGIO_SPENTO = "Caricamento momentaneamente non disponibile."
MESSAGGIO_ERRORE = "Caricamento non riuscito, riprova."
LIMITI_DEL_FILE = (
    f"una foto o uno screenshot JPEG, PNG o WEBP fino a {in_mb(DIMENSIONE_MASSIMA_BYTE)}"
)
MESSAGGIO_FILE_RESPINTO = f"File non accettato: serve {LIMITI_DEL_FILE}."
MESSAGGIO_INVIO_FALLITO = (
    f"Il file non è arrivato. Serve {LIMITI_DEL_FILE}. Se il file va bene, ricarica la pagina e "
    "riprova: la sessione potrebbe essere scaduta."
)


def messaggio_gia_salvato(salvato: ScontrinoSalvato) -> str:
    """Il file respinto perché il suo scontrino è già salvato: data e ora come stampate, totale."""
    quando = salvato.data_ora.strftime("%d/%m/%Y %H:%M")
    return (
        f"File già caricato: lo scontrino è già salvato ({quando}, totale {euro(salvato.totale)})."
    )


def registra(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    posti: asyncio.Semaphore,
    caricamento_acceso: bool = True,
    orologio: Orologio = orologio_utc,
) -> None:
    @ui.page(PERCORSO_CARICAMENTO)
    def caricamento() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        def mostra(messaggio: str) -> None:
            esito.set_text(messaggio)
            esito.set_visibility(True)

        def respingi(messaggio: str) -> None:
            uploader.reset()
            mostra(messaggio)

        async def caricato(evento: events.UploadEventArguments) -> None:
            # Anche qui, non solo nell'uploader disabilitato: è il server a decidere.
            if not caricamento_acceso:
                return
            if evento.file.size() > DIMENSIONE_MASSIMA_BYTE:
                respingi(Rifiuto.TROPPO_GRANDE.messaggio)
                return
            async with posti:
                await leggi_e_accoda(evento)

        async def leggi_e_accoda(evento: events.UploadEventArguments) -> None:
            contenuto = await evento.file.read()
            rifiuto = motivo_rifiuto(contenuto)
            if rifiuto is not None:
                respingi(rifiuto.messaggio)
                return
            try:
                # Dopo dimensione e formato, prima dello Storage e della coda.
                trovato = await cerca_doppione(
                    session_factory, user_id=user_id, contenuto=contenuto
                )
                rifiutato = (
                    None
                    if trovato is not None
                    else await verifica_ammissione(
                        session_factory,
                        user_id=user_id,
                        richiesta=NUOVO_SCONTRINO,
                        adesso=orologio(),
                    )
                )
                nuovo = (
                    None
                    if trovato is not None or rifiutato is not None
                    else await carica_scontrino(
                        session_factory,
                        storage,
                        user_id=user_id,
                        contenuto=contenuto,
                        content_type=evento.file.content_type,
                    )
                )
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                # Storage o database giù: nessun `Job` accodato e nessun originale rimasto
                # (`carica_scontrino`). Solo il tipo nel log, nessun dato nel messaggio.
                log.warning("Caricamento non riuscito: %s", type(errore).__name__)
                respingi(MESSAGGIO_ERRORE)
                return
            if rifiutato is not None:
                respingi(messaggio_rifiuto(rifiutato))
                return
            match trovato:
                case GiaSalvato(salvato):
                    respingi(messaggio_gia_salvato(salvato))
                case BozzaGiaAperta(job_id):
                    ui.navigate.to(percorso_job(job_id))
            if nuovo is not None:
                ui.navigate.to(percorso_job(nuovo))

        titolo_pagina("Carica uno scontrino")
        if not caricamento_acceso:
            ui.label(MESSAGGIO_SPENTO).mark("caricamento-spento")
        uploader = (
            ui.upload(
                label="Foto o screenshot dello scontrino (JPEG, PNG o WEBP, massimo "
                f"{in_mb(DIMENSIONE_MASSIMA_BYTE)})",
                auto_upload=True,
                # Il limite del browser evita di spedire file enormi; non sostituisce
                # `motivo_rifiuto`.
                max_file_size=DIMENSIONE_MASSIMA_BYTE,
                on_upload=caricato,
                on_rejected=lambda: respingi(MESSAGGIO_FILE_RESPINTO),
            )
            .on("failed", lambda: respingi(MESSAGGIO_INVIO_FALLITO), args=[])
            .mark("caricamento")
        )
        # Spento: l'uploader resta visibile ma disabilitato, e NiceGUI rifiuta l'invio (403).
        uploader.set_enabled(caricamento_acceso)
        esito = ui.label("").mark("esito-caricamento")
        esito.set_visibility(False)
        return None
