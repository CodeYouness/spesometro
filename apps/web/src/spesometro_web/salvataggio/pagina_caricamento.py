"""Pagina di caricamento: si sceglie la foto o lo screenshot e si arriva alla pagina del `Job`.

Prima di toccare lo Storage il file passa dalla validazione (`motivo_rifiuto`): un file respinto
non lascia nulla nello Storage né in coda. Poi il doppione per impronta (`cerca_doppione`): con
lo scontrino già salvato il file è respinto con data e totale; con una bozza aperta si va alla
pagina del suo `Job`; in entrambi i casi niente Storage né `Job` nuovo. Con il caricamento
spento (`CARICAMENTO_SCONTRINI`) la pagina lo dice e non accoda nulla; il worker non lo legge,
i `Job` in coda proseguono.
"""

from nicegui import events, ui
from spesometro_db.coda import FabbricaSessioni
from starlette.responses import RedirectResponse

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
from spesometro_web.storage import ErroreStorage, Storage

PERCORSO_CARICAMENTO = "/scontrini/carica"
MESSAGGIO_SPENTO = "Caricamento momentaneamente non disponibile."
MESSAGGIO_STORAGE = "Caricamento non riuscito, riprova."


def messaggio_gia_salvato(salvato: ScontrinoSalvato) -> str:
    """Il file respinto perché il suo scontrino è già salvato: data e ora come stampate, totale."""
    quando = salvato.data_ora.strftime("%d/%m/%Y %H:%M")
    return (
        f"File già caricato: lo scontrino è già salvato ({quando}, totale {euro(salvato.totale)})."
    )


def registra(
    *, session_factory: FabbricaSessioni, storage: Storage, caricamento_acceso: bool = True
) -> None:
    @ui.page(PERCORSO_CARICAMENTO)
    def caricamento() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        def mostra(messaggio: str) -> None:
            esito.set_text(messaggio)
            esito.set_visibility(True)

        async def caricato(evento: events.UploadEventArguments) -> None:
            # Anche qui, non solo nell'uploader disabilitato: è il server a decidere.
            if not caricamento_acceso:
                return
            contenuto = await evento.file.read()
            rifiuto = motivo_rifiuto(contenuto)
            if rifiuto is not None:
                uploader.reset()
                mostra(rifiuto.messaggio)
                return
            # Dopo dimensione e formato, prima dello Storage e della coda.
            match await cerca_doppione(session_factory, user_id=user_id, contenuto=contenuto):
                case GiaSalvato(salvato):
                    uploader.reset()
                    mostra(messaggio_gia_salvato(salvato))
                    return
                case BozzaGiaAperta(job_id):
                    ui.navigate.to(percorso_job(job_id))
                    return
            try:
                job_id = await carica_scontrino(
                    session_factory,
                    storage,
                    user_id=user_id,
                    contenuto=contenuto,
                    content_type=evento.file.content_type,
                )
            except ErroreStorage:
                # L'originale non è nello Storage: nessun `Job` accodato.
                uploader.reset()
                mostra(MESSAGGIO_STORAGE)
                return
            ui.navigate.to(percorso_job(job_id))

        ui.label("Carica uno scontrino").classes("text-2xl")
        if not caricamento_acceso:
            ui.label(MESSAGGIO_SPENTO).mark("caricamento-spento")
        uploader = ui.upload(
            label="Foto o screenshot dello scontrino (JPEG, PNG o WEBP, massimo 5 MB)",
            auto_upload=True,
            # Il limite del browser evita di spedire file enormi; non sostituisce `motivo_rifiuto`.
            max_file_size=DIMENSIONE_MASSIMA_BYTE,
            on_upload=caricato,
            on_rejected=lambda: mostra(Rifiuto.TROPPO_GRANDE.messaggio),
        ).mark("caricamento")
        # Spento: l'uploader resta visibile ma disabilitato, e NiceGUI rifiuta l'invio (403).
        uploader.set_enabled(caricamento_acceso)
        esito = ui.label("").mark("esito-caricamento")
        esito.set_visibility(False)
        return None
