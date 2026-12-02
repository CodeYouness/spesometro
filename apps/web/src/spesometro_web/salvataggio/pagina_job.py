"""Pagina del `Job` di estrazione: per ora dice che l'estrazione è in attesa.

Un `Job` di un altro utente, uno inesistente e un id non valido rispondono come una pagina che
non esiste (404, la stessa pagina di NiceGUI per un percorso sconosciuto).
"""

import uuid

from nicegui import ui
from nicegui.error import error_content
from spesometro_core import StatoJob
from spesometro_db.coda import FabbricaSessioni
from starlette.exceptions import HTTPException
from starlette.responses import RedirectResponse

from spesometro_web.salvataggio.letture import job_di_estrazione
from spesometro_web.sessione import utente_corrente_id

PREFISSO_JOB = "/scontrini/job/"

MESSAGGI_STATO = {StatoJob.PENDING.value: "Estrazione in attesa"}


def percorso_job(job_id: uuid.UUID) -> str:
    return f"{PREFISSO_JOB}{job_id}"


def _pagina_inesistente() -> None:
    ui.context.client.status_code = 404
    error_content(404, HTTPException(404))


def registra(*, session_factory: FabbricaSessioni) -> None:
    @ui.page(PREFISSO_JOB + "{job_id}")
    async def pagina_job(job_id: str) -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        try:
            id_job = uuid.UUID(job_id)
        except ValueError:
            _pagina_inesistente()
            return None
        job = await job_di_estrazione(session_factory, user_id=user_id, job_id=id_job)
        if job is None:
            _pagina_inesistente()
            return None
        ui.label(MESSAGGI_STATO.get(job.stato, job.stato)).mark("stato-job")
        return None
