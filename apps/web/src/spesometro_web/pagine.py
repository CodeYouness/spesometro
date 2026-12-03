"""Pagine `/login` e home. Registrate da `registra_pagine` con le dipendenze iniettate."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import assert_never
from urllib.parse import urlsplit

from nicegui import app, ui
from spesometro_core import StatoJob
from starlette.responses import RedirectResponse

from spesometro_web.esiti import (
    CredenzialiErrate,
    Esito,
    Riuscito,
    ServizioNonDisponibile,
    TroppiTentativi,
)
from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.letture import BozzaAperta, LetturaBozzeAperte
from spesometro_web.salvataggio.pagina_caricamento import PERCORSO_CARICAMENTO
from spesometro_web.salvataggio.pagina_job import percorso_job
from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA, euro, scontrino_della_bozza
from spesometro_web.sessione import (
    CHIAVE_EMAIL,
    apri_sessione,
    sessione_presente,
    utente_corrente_id,
)

log = logging.getLogger(__name__)

type FunzioneAccesso = Callable[[str, str, str], Awaitable[Esito]]

HOME = "/"

MESSAGGIO_CREDENZIALI_ERRATE = "Email o password non corrette."
MESSAGGIO_SERVIZIO_NON_DISPONIBILE = "Servizio di accesso non disponibile. Riprova tra poco."
MESSAGGIO_TROPPI_TENTATIVI = "Troppi tentativi di accesso. Riprova più tardi."
TESTO_IN_ESTRAZIONE = "In estrazione"


def messaggio_per(esito: CredenzialiErrate | ServizioNonDisponibile | TroppiTentativi) -> str:
    match esito:
        case CredenzialiErrate():
            return MESSAGGIO_CREDENZIALI_ERRATE
        case ServizioNonDisponibile():
            return MESSAGGIO_SERVIZIO_NON_DISPONIBILE
        case TroppiTentativi():
            return MESSAGGIO_TROPPI_TENTATIVI
        case _:
            assert_never(esito)


def ritorno_sicuro(destinazione: str) -> str:
    """Ammette solo percorsi interni: una sola barra iniziale, nessuno schema né host."""
    if "\\" in destinazione or not destinazione.startswith("/") or destinazione.startswith("//"):
        return HOME
    parti = urlsplit(destinazione)
    if parti.scheme or parti.netloc:
        return HOME
    return destinazione


def testo_bozza(bozza: BozzaAperta) -> str:
    """L'indicazione minima di una bozza aperta: in estrazione, o da confermare con catena e totale.

    Solo dati già nel `risultato` (redatto); nessun URL del bucket.
    """
    if bozza.stato != StatoJob.DONE.value:
        return TESTO_IN_ESTRAZIONE
    scontrino = scontrino_della_bozza(bozza.risultato or {})
    return f"Da confermare: {NOMI_CATENA[scontrino.catena]}, totale {euro(scontrino.totale)}"


def registra_pagine(
    *, accedi: FunzioneAccesso, orologio: Orologio, bozze_aperte: LetturaBozzeAperte
) -> None:
    """`bozze_aperte` legge le bozze aperte dell'utente della sessione per l'elenco della home."""

    @ui.page("/login")
    def login(redirect_to: str = HOME) -> RedirectResponse | None:
        if sessione_presente(app.storage.user):
            return RedirectResponse(HOME)
        client = ui.context.client.request.client
        indirizzo = client.host if client else ""

        async def prova() -> None:
            esito = await accedi(email.value, password.value, indirizzo)
            if isinstance(esito, Riuscito):
                apri_sessione(app.storage.user, esito.user_id, esito.email, orologio())
                ui.navigate.to(ritorno_sicuro(redirect_to))
                return
            errore.set_text(messaggio_per(esito))

        email = ui.input("Email").props("type=email autocomplete=username").mark("email")
        password = (
            ui.input("Password", password=True, password_toggle_button=True)
            .props("autocomplete=current-password")
            .on("keydown.enter", prova)
            .mark("password")
        )
        ui.button("Accedi", on_click=prova).mark("accedi")
        errore = ui.label().classes("text-negative").mark("errore")
        return None

    @ui.page(HOME)
    async def home() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        def esci() -> None:
            app.storage.user.clear()
            ui.navigate.to("/login")

        ui.label("Spesometro").classes("text-2xl")
        ui.label(app.storage.user[CHIAVE_EMAIL]).mark("email-utente")
        ui.link("Carica uno scontrino", PERCORSO_CARICAMENTO).mark("link-caricamento")
        ui.button("Esci", on_click=esci).mark("esci")
        try:
            bozze = await bozze_aperte(user_id)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Database giù: la home resta usabile, senza elenco. Solo il tipo nel log.
            log.warning("Bozze aperte non lette: %s", type(errore).__name__)
            bozze = []
        if bozze:
            with ui.column().mark("bozze-aperte"):
                ui.label("Bozze aperte").classes("text-lg")
                for bozza in bozze:
                    ui.link(testo_bozza(bozza), percorso_job(bozza.id)).mark("bozza-aperta")
        return None
