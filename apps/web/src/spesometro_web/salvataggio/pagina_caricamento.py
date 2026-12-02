"""Pagina di caricamento: si sceglie la foto o lo screenshot e si arriva alla pagina del `Job`."""

from nicegui import events, ui
from spesometro_db.coda import FabbricaSessioni
from starlette.responses import RedirectResponse

from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.salvataggio.pagina_job import percorso_job
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.storage import Storage

PERCORSO_CARICAMENTO = "/scontrini/carica"


def registra(*, session_factory: FabbricaSessioni, storage: Storage) -> None:
    @ui.page(PERCORSO_CARICAMENTO)
    def caricamento() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        async def caricato(evento: events.UploadEventArguments) -> None:
            job_id = await carica_scontrino(
                session_factory,
                storage,
                user_id=user_id,
                contenuto=await evento.file.read(),
                content_type=evento.file.content_type,
            )
            ui.navigate.to(percorso_job(job_id))

        ui.label("Carica uno scontrino").classes("text-2xl")
        ui.upload(
            label="Foto o screenshot dello scontrino", auto_upload=True, on_upload=caricato
        ).mark("caricamento")
        return None
