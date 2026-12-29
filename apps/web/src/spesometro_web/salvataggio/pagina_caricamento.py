"""«Aggiungi uno scontrino»: fotocamera o galleria, e si arriva alla pagina del `Job`.

I tasti e la ricezione sono quelli di `foto.py`, gli stessi della barra in basso; un file
respinto non lascia nulla nello Storage né in coda, e il messaggio va nell'etichetta
`esito-caricamento`. Con il caricamento spento (`CARICAMENTO_SCONTRINI`) la pagina lo dice e non
ha tasti né uploader; il worker non lo legge, i `Job` in coda proseguono.
"""

from nicegui import ui
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.salvataggio.foto import Ricezione, etichetta_esito, ingresso_foto, tasti_foto
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo as titolo_pagina

PERCORSO_CARICAMENTO = "/scontrini/carica"
MESSAGGIO_SPENTO = "Caricamento momentaneamente non disponibile."
TESTO_CONSIGLIO = (
    "Riempi lo schermo con lo scontrino. Va bene anche lo screenshot dello scontrino dall'app "
    "del supermercato."
)


def registra(*, ricevi: Ricezione, caricamento_acceso: bool = True) -> None:
    @ui.page(PERCORSO_CARICAMENTO)
    def caricamento() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        titolo_pagina("Aggiungi uno scontrino")
        if not caricamento_acceso:
            ui.label(MESSAGGIO_SPENTO).mark("caricamento-spento")
            return None
        tasti_foto(ingresso_foto(user_id, ricevi=ricevi, mostra=etichetta_esito()))
        ui.label(TESTO_CONSIGLIO).classes("sc-prosa")
        return None
