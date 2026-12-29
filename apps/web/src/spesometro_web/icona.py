"""«Metti Spesometro sul telefono»: la guida all'icona sulla schermata Home (S6-2).

`mostra_guida_icona` disegna i passi per iPhone e per Android, tutti e due: riconoscere il
telefono dal browser sbaglia spesso. La usano la pagina `/icona` e il benvenuto di S6-3. L'app
sulla Home nasce dal manifest e dalle icone di `stile/static/`, senza service worker: niente uso
senza rete, niente notifiche.
"""

from nicegui import ui
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo, titolo_sezione

PERCORSO_ICONA = "/icona"
TITOLO = "Metti Spesometro sul telefono"
PASSI = {
    "iPhone": (
        "Apri Spesometro in Safari.",
        "Tocca Condividi, il quadrato con la freccia in su.",
        'Scorri e tocca "Aggiungi alla schermata Home".',
        'Tocca "Aggiungi".',
    ),
    "Android": (
        "Apri Spesometro in Chrome.",
        "Tocca i tre puntini in alto a destra.",
        'Tocca "Aggiungi a schermata Home" (su alcuni telefoni "Installa app").',
        "Conferma.",
    ),
}
TESTO_DOPO = (
    "Da adesso apri Spesometro dall'icona. La prima volta può chiederti di nuovo email e password."
)
TESTO_DA_UN_MESSAGGIO = (
    "Se hai aperto il link da un messaggio e non trovi il tasto, apri prima la pagina in Safari "
    "o in Chrome."
)


def mostra_guida_icona() -> None:
    with ui.column().classes("sc-prosa gap-4").mark("guida-icona"):
        for telefono, passi in PASSI.items():
            with ui.column().classes("sc-carta w-full gap-2 q-pa-md"):
                titolo_sezione(telefono)
                for n, passo in enumerate(passi, start=1):
                    ui.label(f"{n}. {passo}")
        ui.label(TESTO_DOPO)
        ui.label(TESTO_DA_UN_MESSAGGIO).classes("sc-secondario")


def registra() -> None:
    @ui.page(PERCORSO_ICONA)
    def icona() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        titolo(TITOLO)
        mostra_guida_icona()
        return None
