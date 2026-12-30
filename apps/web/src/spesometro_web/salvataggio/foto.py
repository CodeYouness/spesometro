"""I tasti che prendono la foto di uno scontrino, sulla pagina e nella barra in basso (S6-2).

`ingresso_foto` crea un `ui.upload` nascosto e restituisce un `IngressoFoto`, che disegna i due
tasti: fotocamera (`capture="environment"`) e galleria. Sono due perché su Android con `capture`
la galleria non si vede. Il tasto è un `<label>` con dentro l'input: il selettore del telefono
si apre solo dentro il tocco, un giro dal server lo perderebbe.

Al cambio dell'input lavora il browser (`stile/static/foto.js`): riduce la foto e la consegna
all'uploader con `addFiles` di Quasar, raggiunto dall'id dell'elemento. L'uploader si nasconde
**solo col CSS**: con `set_visibility(False)` NiceGUI rifiuta l'invio (403).

Mentre la foto parte si vede la fascia «Invio la foto…», creata qui e accesa dal browser; la
spegne `foto.js` se l'invio fallisce, il server quando ha finito. `Accodato` e `BozzaGiaAperta`
portano alla pagina del `Job`; per gli altri esiti il messaggio va a `mostra`, che lo mette dove
vuole la pagina.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import assert_never

from nicegui import events, ui
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.limiti_file import in_mb
from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.caricamento import (
    DIMENSIONE_MASSIMA_BYTE,
    Accodato,
    BozzaGiaAperta,
    EsitoRicezione,
    GiaSalvato,
    NonRiuscito,
    Respinto,
    Rifiuto,
    ricevi_scontrino,
)
from spesometro_web.salvataggio.letture import ScontrinoSalvato
from spesometro_web.salvataggio.pagina_job import percorso_job
from spesometro_web.salvataggio.vista_bozza import euro
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

TESTO_FOTOCAMERA = "Fai una foto"
TESTO_GALLERIA = "Scegli dalla galleria"
TESTO_INVIO = "Invio la foto…"
MESSAGGIO_ERRORE = "Caricamento non riuscito, riprova."
LIMITI_DEL_FILE = (
    f"una foto o uno screenshot JPEG, PNG o WEBP fino a {in_mb(DIMENSIONE_MASSIMA_BYTE)}"
)
MESSAGGIO_FILE_RESPINTO = f"File non accettato: serve {LIMITI_DEL_FILE}."
MESSAGGIO_INVIO_FALLITO = (
    f"Il file non è arrivato. Serve {LIMITI_DEL_FILE}. Se il file va bene, ricarica la pagina e "
    "riprova: la sessione potrebbe essere scaduta."
)

# Un file dell'utente della sessione, letto e ricevuto: la stessa per tutti i tasti dell'app.
type Ricezione = Callable[[uuid.UUID, ui.upload.FileUpload], Awaitable[EsitoRicezione]]


def ricezione(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    orologio: Orologio,
    posti: asyncio.Semaphore,
) -> Ricezione:
    """`ricevi_scontrino` legata alle dipendenze dell'app. La dimensione si controlla prima di
    leggere; il file si legge in uno dei `posti` del processo (ADR 0044)."""

    async def ricevi(user_id: uuid.UUID, file: ui.upload.FileUpload) -> EsitoRicezione:
        if file.size() > DIMENSIONE_MASSIMA_BYTE:
            return Respinto(Rifiuto.TROPPO_GRANDE.messaggio)
        async with posti:
            return await ricevi_scontrino(
                session_factory,
                storage,
                user_id=user_id,
                contenuto=await file.read(),
                content_type=file.content_type,
                adesso=orologio(),
            )

    return ricevi


def messaggio_gia_salvato(salvato: ScontrinoSalvato) -> str:
    """Il file respinto perché il suo scontrino è già salvato: data e ora come stampate, totale."""
    quando = salvato.data_ora.strftime("%d/%m/%Y %H:%M")
    return (
        f"File già caricato: lo scontrino è già salvato ({quando}, totale {euro(salvato.totale)})."
    )


class IngressoFoto:
    """L'uploader nascosto e la fascia di una pagina; disegna i tasti che li usano."""

    def __init__(self, uploader: ui.upload, fascia: ui.element) -> None:
        self._uploader = uploader
        self._fascia = fascia

    def tasto_fotocamera(
        self, *, marker: str = "foto-fotocamera", etichetta: str | None = None
    ) -> ui.element:
        """Il contenitore del tasto che apre la fotocamera dietro: chi chiama ci mette dentro
        il testo, o l'icona con `etichetta` per i lettori di schermo, e le classi."""
        nome = f' aria-label="{etichetta}"' if etichetta else ""
        return self._tasto(f'accept="image/*" capture="environment"{nome}', marker)

    def tasto_galleria(self, *, marker: str = "foto-galleria") -> ui.element:
        """Lo stesso per la galleria (su computer, la scelta del file)."""
        return self._tasto('accept="image/*"', marker)

    def _tasto(self, props: str, marker: str) -> ui.element:
        with ui.element("label").classes("sc-tasto-foto") as tasto:
            ui.element("input").props(f'type="file" {props}').classes("sr-only").on(
                "change",
                js_handler=(
                    "(e) => window.spesometroFoto.scelta(e.target, "
                    f"{self._uploader.id}, {self._fascia.id})"
                ),
            ).mark(marker)
        return tasto


def ingresso_foto(
    user_id: uuid.UUID,
    *,
    ricevi: Ricezione,
    mostra: Callable[[str], None],
    marker: str = "caricamento",
) -> IngressoFoto:
    """`user_id` dalla sessione, mai dal browser; `mostra` riceve il messaggio di un file che non
    arriva a una pagina del `Job`. `marker` è quello dell'uploader."""

    def finito(messaggio: str) -> None:
        uploader.reset()
        ui.run_javascript(f"window.spesometroFoto.finito({fascia.id})")
        mostra(messaggio)

    async def arrivata(evento: events.UploadEventArguments) -> None:
        try:
            esito = await ricevi(user_id, evento.file)
        except OSError as errore:  # il file temporaneo non si legge
            log.warning("Foto non letta: %s", type(errore).__name__)
            esito = NonRiuscito()
        match esito:
            case Accodato(job_id) | BozzaGiaAperta(job_id):
                ui.navigate.to(percorso_job(job_id))
            case GiaSalvato(salvato):
                finito(messaggio_gia_salvato(salvato))
            case Respinto(messaggio):
                finito(messaggio)
            case NonRiuscito():
                finito(MESSAGGIO_ERRORE)
            case _:
                assert_never(esito)

    fascia = ui.label(TESTO_INVIO).classes("sc-invio-foto").props('role="status"')
    fascia.mark("invio-foto")
    uploader = (
        ui.upload(
            auto_upload=True,
            # Il limite del browser evita di spedire file enormi; non sostituisce
            # `motivo_rifiuto`.
            max_file_size=DIMENSIONE_MASSIMA_BYTE,
            on_upload=arrivata,
            on_rejected=lambda: finito(MESSAGGIO_FILE_RESPINTO),
        )
        .on("failed", lambda: finito(MESSAGGIO_INVIO_FALLITO), args=[])
        # Senza rete il server non può spegnere la fascia.
        .on("failed", js_handler=f"() => window.spesometroFoto.finito({fascia.id})")
        .classes("sc-nascosta")
        .mark(marker)
    )
    return IngressoFoto(uploader, fascia)


def tasti_foto(ingresso: IngressoFoto) -> None:
    """I due tasti delle pagine: nero la fotocamera, link blu la galleria (DESIGN.md)."""
    with ui.row().classes("items-center gap-4"):
        with ingresso.tasto_fotocamera().classes("sc-bottone-nero"):
            ui.label(TESTO_FOTOCAMERA)
        with ingresso.tasto_galleria().classes("sc-tasto-link"):
            ui.label(TESTO_GALLERIA)


def etichetta_esito() -> Callable[[str], None]:
    """L'etichetta delle pagine per il messaggio di un file non accettato: si vede solo dopo."""
    esito = ui.label("").props('role="status"').mark("esito-caricamento")
    esito.set_visibility(False)

    def mostra(messaggio: str) -> None:
        esito.set_text(messaggio)
        esito.set_visibility(True)

    return mostra
