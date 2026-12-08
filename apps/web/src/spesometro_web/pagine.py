"""Pagine `/login` e home. Registrate da `registra_pagine` con le dipendenze iniettate."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import assert_never
from urllib.parse import urlsplit

from nicegui import app, ui
from spesometro_core import StatoJob
from starlette.responses import RedirectResponse

from spesometro_web.chat import PERCORSO_CHAT
from spesometro_web.cornice import cornice
from spesometro_web.esiti import (
    CredenzialiErrate,
    Esito,
    Riuscito,
    ServizioNonDisponibile,
    TroppiTentativi,
)
from spesometro_web.lista.pagina import PERCORSO_LISTA
from spesometro_web.magazzino import PERCORSO_MAGAZZINO
from spesometro_web.matching.riprova import (
    FunzioneRiprova,
    LetturaMatchingHome,
    ScontrinoConRigheDaAbbinare,
    StatoMatchingHome,
    messaggio_riprova,
    offri_riprova,
    testo_elementi_in_revisione,
    testo_righe_da_abbinare,
    testo_scontrino,
)
from spesometro_web.orologio import Orologio
from spesometro_web.preferenze import PERCORSO_PREFERENZE
from spesometro_web.privacy import PERCORSO_PRIVACY
from spesometro_web.revisione import PERCORSO_REVISIONE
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
from spesometro_web.volantini.home import LetturaVolantiniHome, mostra_volantini_home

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


type Clic = Callable[[], Awaitable[None]]


def _mostra_scontrino(scontrino: ScontrinoConRigheDaAbbinare, riprova: Clic) -> None:
    with ui.row().mark(f"scontrino-da-abbinare scontrino-da-abbinare-{scontrino.receipt_id}"):
        ui.label(testo_scontrino(scontrino))
        if offri_riprova(scontrino):
            ui.button("Riprova", on_click=riprova).mark(f"riprova riprova-{scontrino.receipt_id}")
        elif scontrino.matching_in_corso:
            ui.label("Abbinamento in corso").mark(
                f"matching-in-corso matching-in-corso-{scontrino.receipt_id}"
            )


def _mostra_matching(stato: StatoMatchingHome, riprova: Callable[[uuid.UUID], Clic]) -> None:
    """I due contatori (anche a zero), il link alla coda e gli scontrini con righe da abbinare."""
    with ui.column().mark("matching-home"):
        ui.label(testo_righe_da_abbinare(stato.righe_da_abbinare)).mark("righe-da-abbinare")
        ui.link(testo_elementi_in_revisione(stato.elementi_in_revisione), PERCORSO_REVISIONE).mark(
            "elementi-in-revisione"
        )
        for scontrino in stato.scontrini:
            _mostra_scontrino(scontrino, riprova(scontrino.receipt_id))


def registra_pagine(
    *,
    accedi: FunzioneAccesso,
    orologio: Orologio,
    bozze_aperte: LetturaBozzeAperte,
    matching_home: LetturaMatchingHome,
    riprova_matching: FunzioneRiprova,
    volantini_home: LetturaVolantiniHome,
) -> None:
    """`volantini_home` legge preparazioni aperte e volantini in lavorazione dell'utente.
    `bozze_aperte` legge le bozze aperte dell'utente della sessione per l'elenco della home;
    `matching_home` i contatori del matching e gli scontrini con righe da abbinare;
    `riprova_matching` accoda un `Job` di matching nuovo per uno scontrino dell'utente."""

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
        ui.link("Privacy", PERCORSO_PRIVACY).mark("link-privacy")
        return None

    @ui.page(HOME)
    async def home() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        def esci() -> None:
            app.storage.user.clear()
            ui.navigate.to("/login")

        ui.label("Spesometro").classes("text-2xl")
        ui.label(app.storage.user[CHIAVE_EMAIL]).mark("email-utente")
        ui.link("Carica uno scontrino", PERCORSO_CARICAMENTO).mark("link-caricamento")
        # Fuori da ciò che legge il database: visibili anche col database giù.
        ui.link("Magazzino", PERCORSO_MAGAZZINO).mark("link-magazzino")
        ui.link("Lista", PERCORSO_LISTA).mark("link-lista")
        ui.link("Preferenze", PERCORSO_PREFERENZE).mark("link-preferenze")
        ui.link("Volantini", "/volantini").mark("link-volantini")
        ui.link("Offerte", "/offerte").mark("link-offerte")
        ui.link("Chat", PERCORSO_CHAT).mark("link-chat")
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
        try:
            mostra_volantini_home(await volantini_home(user_id))
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Database giù: la home resta usabile, senza volantini. Solo il tipo nel log.
            log.warning("Volantini aperti non letti: %s", type(errore).__name__)

        @ui.refreshable
        async def matching() -> None:
            try:
                stato = await matching_home(user_id)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                # Database giù: la home resta usabile, senza contatori. Solo il tipo nel log.
                log.warning("Contatori del matching non letti: %s", type(errore).__name__)
                return
            _mostra_matching(stato, riprova)

        def riprova(receipt_id: uuid.UUID) -> Clic:
            async def clic() -> None:
                esito = await riprova_matching(user_id, receipt_id)
                ui.notify(messaggio_riprova(esito))
                await matching.refresh()

            return clic

        await matching()
        return None
