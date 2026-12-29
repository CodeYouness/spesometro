"""Pagina del `Job` di estrazione: attesa → bozza → esito.

Finché il `Job` è `pending` o `running` un timer lo rilegge e, quando cambia, ridisegna la
pagina; poi il timer si ferma. Per `done` con esito `da_confermare` mostra la bozza
(`vista_bozza`); per ogni altro stato ed esito il suo messaggio. I ticket che producono quegli
stati (conferma, errori, doppioni, scarto, scadenza) non toccano questa pagina.

Un `Job` di un altro utente, uno inesistente e un id non valido rispondono come una pagina che
non esiste (404, la stessa pagina di NiceGUI per un percorso sconosciuto).
"""

import logging
import uuid

from nicegui import ui
from spesometro_core import StatoJob
from spesometro_db.coda import FabbricaSessioni
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.consumo_modello import consumo_da_risultato, riga_consumo
from spesometro_web.cornice import SCONTRINI, cornice
from spesometro_web.guardrail import (
    TESTO_ESTRAZIONE_IN_ATTESA,
    LetturaAllarme,
    intervallo_di_rilettura,
)
from spesometro_web.inesistente import pagina_inesistente, pagina_non_disponibile
from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.esecuzione import CHIAVE_RECEIPT_ID, EsitoBozza
from spesometro_web.salvataggio.letture import (
    JobDiEstrazione,
    ScontrinoSalvato,
    job_di_estrazione,
    scontrino_salvato,
)
from spesometro_web.salvataggio.vista_bozza import (
    ContestoBozza,
    euro,
    mostra_bozza,
    percorso_riepilogo,
)
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

PREFISSO_JOB = "/scontrini/job/"
IN_CORSO = frozenset({StatoJob.PENDING.value, StatoJob.RUNNING.value})

MESSAGGI_STATO = {
    StatoJob.PENDING.value: "Estrazione in attesa",
    StatoJob.RUNNING.value: "Estrazione in corso",
    StatoJob.FAILED.value: "Estrazione non riuscita: riprova con un'altra foto.",
}
MESSAGGI_ESITO = {
    EsitoBozza.CONFERMATA.value: "Scontrino confermato e salvato.",
    EsitoBozza.SCARTATA.value: "Bozza scartata.",
    EsitoBozza.SCADUTA.value: "Bozza scaduta: non è stata confermata entro 7 giorni.",
    EsitoBozza.DUPLICATA.value: "Questo scontrino è già salvato.",
}


def percorso_job(job_id: uuid.UUID) -> str:
    return f"{PREFISSO_JOB}{job_id}"


def messaggio_job(
    stato: str, esito: str | None, salvato: ScontrinoSalvato | None = None
) -> str | None:
    """Il messaggio della pagina dato stato ed esito; `None` quando va mostrata la bozza.

    Per il doppione `salvato` è lo scontrino già presente: il messaggio ne dice data e totale.
    """
    if stato != StatoJob.DONE.value:
        return MESSAGGI_STATO.get(stato, stato)
    if esito == EsitoBozza.DA_CONFERMARE.value:
        return None
    if esito == EsitoBozza.DUPLICATA.value and salvato is not None:
        quando = salvato.data_ora.strftime("%d/%m/%Y %H:%M")
        return f"Questo scontrino è già salvato: {quando}, totale {euro(salvato.totale)}."
    return MESSAGGI_ESITO.get(esito or "", "Estrazione completata.")


def _receipt_id(job: JobDiEstrazione) -> uuid.UUID | None:
    """Lo scontrino nato dalla bozza, o già salvato per un doppione."""
    try:
        return uuid.UUID(str((job.risultato or {}).get(CHIAVE_RECEIPT_ID)))
    except ValueError:
        return None


async def _salvato_del_doppione(
    session_factory: FabbricaSessioni, user_id: uuid.UUID, job: JobDiEstrazione
) -> ScontrinoSalvato | None:
    receipt_id = _receipt_id(job)
    if job.esito != EsitoBozza.DUPLICATA.value or receipt_id is None:
        return None
    return await scontrino_salvato(session_factory, user_id=user_id, receipt_id=receipt_id)


def registra(*, session_factory: FabbricaSessioni, storage: Storage, orologio: Orologio) -> None:
    allarme = LetturaAllarme(session_factory, orologio)

    async def in_attesa(job: JobDiEstrazione) -> bool:
        return job.stato == StatoJob.PENDING.value and await allarme()

    @ui.page(PREFISSO_JOB + "{job_id}")
    async def pagina_job(job_id: str) -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        try:
            id_job = uuid.UUID(job_id)
        except ValueError:
            pagina_inesistente()
            return None
        try:
            job = await job_di_estrazione(session_factory, user_id=user_id, job_id=id_job)
            attende = job is not None and await in_attesa(job)
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Prima lettura non riuscita: %s", type(errore).__name__)
            pagina_non_disponibile()
            return None
        if job is None:
            pagina_inesistente()
            return None

        area = ui.column().classes("w-full").mark("contenuto-job")
        ui.link("Tutti i tuoi scontrini", SCONTRINI).mark("link-tutti-gli-scontrini")
        mostrato = (job, attende)
        timer: ui.timer | None = None

        async def disegna(job: JobDiEstrazione, attende: bool) -> None:
            salvato = await _salvato_del_doppione(session_factory, user_id, job)
            area.clear()
            with area:
                messaggio = (
                    TESTO_ESTRAZIONE_IN_ATTESA
                    if attende
                    else messaggio_job(job.stato, job.esito, salvato)
                )
                if messaggio is None:
                    mostra_bozza(job.risultato or {}, contesto)
                else:
                    ui.label(messaggio).mark("stato-job")
                receipt_id = _receipt_id(job)
                if job.esito == EsitoBozza.CONFERMATA.value and receipt_id is not None:
                    ui.link("Vedi il riepilogo", percorso_riepilogo(receipt_id)).mark(
                        "link-riepilogo"
                    )
                riga_consumo(*consumo_da_risultato(job.risultato), marker="consumo-job")

        async def aggiorna() -> None:
            # Nessun `except`: un errore lo gestisce NiceGUI e il timer riprova;
            # `CancelledError` si propaga.
            nonlocal mostrato
            letto = await job_di_estrazione(session_factory, user_id=user_id, job_id=id_job)
            if letto is None:
                return
            attende = await in_attesa(letto)
            if (letto, attende) != mostrato:
                mostrato = (letto, attende)
                await disegna(letto, attende)
            if timer is not None:
                timer.interval = intervallo_di_rilettura(attende)
                if letto.stato not in IN_CORSO:
                    timer.cancel()

        contesto = ContestoBozza(
            session_factory=session_factory,
            storage=storage,
            orologio=orologio,
            user_id=user_id,
            job_id=id_job,
            aggiorna=aggiorna,
        )
        await disegna(job, attende)
        if job.stato in IN_CORSO:
            timer = ui.timer(intervallo_di_rilettura(attende), aggiorna, immediate=False)
        return None
