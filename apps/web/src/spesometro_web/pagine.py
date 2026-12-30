"""Pagine `/login` e home. Registrate da `registra_pagine` con le dipendenze iniettate."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import assert_never
from urllib.parse import urlsplit

from nicegui import app, ui
from spesometro_core import StatoJob
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.sessioni import SessioneAperta
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.controllo_sessioni import ControlloSessioni
from spesometro_web.cornice import ICONA, SCONTRINI, cornice
from spesometro_web.esiti import (
    CredenzialiErrate,
    Esito,
    EsitoNegativo,
    Riuscito,
    ServizioNonDisponibile,
    TentativoInCorso,
    TroppiTentativi,
)
from spesometro_web.indirizzo import indirizzo_del_chiamante
from spesometro_web.matching.riprova import (
    TESTO_MATCHING_FALLITO,
    FunzioneRiprova,
    LetturaMatchingHome,
    ScontrinoConRigheDaAbbinare,
    StatoMatchingHome,
    messaggio_riprova,
    offri_riprova,
    segnala_fallito,
    testo_elementi_in_revisione,
    testo_righe_da_abbinare,
    testo_scontrino,
)
from spesometro_web.orologio import Orologio
from spesometro_web.presentazione_accesso import (
    TESTO_REGISTRAZIONE,
    mostra_presentazione,
)
from spesometro_web.privacy import PERCORSO_PRIVACY
from spesometro_web.revisione import PERCORSO_REVISIONE
from spesometro_web.revisione.formati_home import FormatiHome, mostra_conferma_formati
from spesometro_web.salvataggio.letture import BozzaAperta, LetturaBozzeAperte
from spesometro_web.salvataggio.pagina_job import percorso_job
from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA, euro, scontrino_della_bozza
from spesometro_web.sessione import (
    apri_sessione,
    sessione_presente,
    utente_corrente_id,
)
from spesometro_web.stile.componenti import etichetta, legenda, titolo
from spesometro_web.volantini.home import (
    LetturaVolantiniHome,
    mostra_offerte_home,
    mostra_volantini_aperti,
)
from spesometro_web.volantini.home_testi import (
    TESTO_NESSUNA_OFFERTA,
    frase_apertura,
    riga_del_giorno,
)

log = logging.getLogger(__name__)

type FunzioneAccesso = Callable[[str, str, str], Awaitable[Esito]]

HOME = "/"
TESTO_OFFERTE_NON_LETTE = "Le offerte non si possono leggere ora: riprova tra poco."

MESSAGGIO_CREDENZIALI_ERRATE = "Email o password non corrette."
MESSAGGIO_SERVIZIO_NON_DISPONIBILE = "Servizio di accesso non disponibile. Riprova tra poco."
MESSAGGIO_TROPPI_TENTATIVI = "Troppi tentativi di accesso. Riprova più tardi."
MESSAGGIO_TENTATIVO_IN_CORSO = "Un altro tentativo di accesso è in corso. Riprova tra poco."
# Home (rifiniture 07): rilettura del matching finché un abbinamento è in corso.
INTERVALLO_MATCHING_S = 3.0
TESTO_RIPROVA_NON_RIUSCITA = (
    "Non sono riuscito a rimettere in coda l'abbinamento: riprova tra poco."
)
TESTO_IN_ESTRAZIONE = "In estrazione"


def messaggio_per(esito: EsitoNegativo) -> str:
    match esito:
        case CredenzialiErrate():
            return MESSAGGIO_CREDENZIALI_ERRATE
        case ServizioNonDisponibile():
            return MESSAGGIO_SERVIZIO_NON_DISPONIBILE
        case TroppiTentativi():
            return MESSAGGIO_TROPPI_TENTATIVI
        case TentativoInCorso():
            return MESSAGGIO_TENTATIVO_IN_CORSO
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
        if segnala_fallito(scontrino):
            ui.label(TESTO_MATCHING_FALLITO).classes("sc-avviso").mark(
                f"matching-fallito matching-fallito-{scontrino.receipt_id}"
            )
        if offri_riprova(scontrino):
            ui.button("Riprova", on_click=riprova).mark(f"riprova riprova-{scontrino.receipt_id}")
        elif scontrino.matching_in_corso:
            ui.label("Abbinamento in corso").mark(
                f"matching-in-corso matching-in-corso-{scontrino.receipt_id}"
            )


def _mostra_matching(stato: StatoMatchingHome, riprova: Callable[[uuid.UUID], Clic]) -> None:
    """I due contatori (anche a zero), il link alla coda e gli scontrini con righe da abbinare."""
    with ui.column().classes("w-full gap-2").mark("matching-home"):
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
    controllo: ControlloSessioni,
    bozze_aperte: LetturaBozzeAperte,
    matching_home: LetturaMatchingHome,
    riprova_matching: FunzioneRiprova,
    volantini_home: LetturaVolantiniHome,
    formati_home: FormatiHome,
) -> None:
    """`volantini_home` legge preparazioni aperte e volantini in lavorazione dell'utente.
    `bozze_aperte` legge le bozze aperte dell'utente della sessione per l'elenco della home;
    `matching_home` i contatori del matching e gli scontrini con righe da abbinare;
    `riprova_matching` accoda un `Job` di matching nuovo per uno scontrino dell'utente;
    `formati_home` legge i formati stimati da chiedere e scrive le risposte."""

    @ui.page("/login")
    def login(redirect_to: str = HOME) -> RedirectResponse | None:
        if sessione_presente(app.storage.user):
            return RedirectResponse(HOME)
        indirizzo = indirizzo_del_chiamante(ui.context.client.request)

        async def prova() -> None:
            esito = await accedi(email.value, password.value, indirizzo)
            if isinstance(esito, Riuscito):
                aperta = SessioneAperta(esito.user_id, esito.email, orologio())
                # Prima l'archivio: ogni sessione aperta ha la sua riga, e quella di un altro
                # account rimasta dallo stesso browser non può tornare dopo un deploy.
                if not await controllo.salva(app.storage.browser["id"], aperta):
                    errore.set_text(MESSAGGIO_SERVIZIO_NON_DISPONIBILE)
                    return
                apri_sessione(app.storage.user, aperta.user_id, aperta.email, aperta.login_at)
                ui.navigate.to(ritorno_sicuro(redirect_to))
                return
            errore.set_text(messaggio_per(esito))

        with ui.element("div").classes("sc-accesso-pagina"):
            mostra_presentazione()
            with ui.column().classes("sc-carta sc-accesso"):
                accedi_titolo = ui.label("Accedi").classes("sc-titolo-sezione")
                accedi_titolo.tag = "h2"
                email = (
                    ui.input("Email")
                    .props("type=email autocomplete=username outlined stack-label")
                    .classes("w-full")
                    .mark("email")
                )
                password = (
                    ui.input("Password", password=True, password_toggle_button=True)
                    .props("autocomplete=current-password outlined stack-label")
                    .classes("w-full")
                    .on("keydown.enter", prova)
                    .mark("password")
                )
                errore = ui.label().classes("sc-errore-accesso").mark("errore")
                ui.button("Accedi", on_click=prova).props(
                    "unelevated no-caps color=primary"
                ).classes("w-full sc-bottone-accedi").mark("accedi")
                with ui.row().classes("w-full justify-between items-center"):
                    ui.label(TESTO_REGISTRAZIONE).classes("text-sm sc-secondario")
                    ui.link("Privacy", PERCORSO_PRIVACY).classes("text-sm").mark("link-privacy")
        return None

    @ui.page(HOME)
    async def home() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        oggi = oggi_in_italia(orologio())
        riga = etichetta(riga_del_giorno(oggi))
        frase = titolo(TESTO_NESSUNA_OFFERTA).mark("frase-apertura")
        with ui.element("div").classes("sc-home"):
            principale = ui.column().classes("sc-home-principale")
            with ui.column().classes("sc-home-laterale"):
                with ui.column().classes("sc-carta w-full gap-3 q-pa-md").mark("da-fare"):
                    etichetta("Da fare")
                    ui.link("Prepara la lista", "/lista").classes("sc-voce-da-fare")
                    ui.link("Controlla cosa sta finendo", "/magazzino").classes("sc-voce-da-fare")
                    ui.link("Tutti i tuoi scontrini", SCONTRINI).classes("sc-voce-da-fare").mark(
                        "link-tutti-gli-scontrini"
                    )
                    # Solo sul telefono, e non dentro l'app già sulla schermata Home.
                    ui.link("Metti l'icona sul telefono", ICONA).classes(
                        "sc-voce-da-fare sc-solo-telefono sc-solo-browser"
                    ).mark("link-metti-icona")
                    laterale = ui.column().classes("w-full gap-3")
                legenda()

        try:
            bozze = await bozze_aperte(user_id)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Database giù: la home resta usabile, senza elenco. Solo il tipo nel log.
            log.warning("Bozze aperte non lette: %s", type(errore).__name__)
            bozze = []
        if bozze:
            with laterale, ui.column().classes("w-full gap-1").mark("bozze-aperte"):
                etichetta("Scontrini da confermare")
                for bozza in bozze:
                    ui.link(testo_bozza(bozza), percorso_job(bozza.id)).mark("bozza-aperta")
        try:
            formati = await formati_home.leggi(user_id)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Database giù: la home resta usabile, senza la scheda. Solo il tipo nel log.
            log.warning("Formati da confermare non letti: %s", type(errore).__name__)
            formati = []
        with principale:
            mostra_conferma_formati(
                user_id, formati, formati_home, percorso_revisione=PERCORSO_REVISIONE
            )
        try:
            stato_volantini = await volantini_home(user_id)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Database giù: la home resta usabile, senza volantini. Solo il tipo nel log.
            log.warning("Volantini aperti non letti: %s", type(errore).__name__)
            frase.set_text(TESTO_OFFERTE_NON_LETTE)
        else:
            frase.set_text(frase_apertura(stato_volantini.offerte))
            riga.set_text(
                riga_del_giorno(oggi, (o.offerta.catena for o in stato_volantini.offerte))
            )
            with principale:
                mostra_offerte_home(stato_volantini.offerte)
            with laterale:
                mostra_volantini_aperti(stato_volantini)

        in_corso = False
        timer: ui.timer | None = None

        @ui.refreshable
        async def matching() -> None:
            nonlocal in_corso
            try:
                stato = await matching_home(user_id)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                # Database giù: la home resta usabile, senza contatori. Solo il tipo nel log.
                log.warning("Contatori del matching non letti: %s", type(errore).__name__)
                return
            in_corso = any(s.matching_in_corso for s in stato.scontrini)
            _mostra_matching(stato, riprova)

        async def rileggi() -> None:
            await matching.refresh()
            if not in_corso and timer is not None:
                timer.deactivate()  # si riaccende con «Riprova»

        def segui() -> None:
            """Finché un abbinamento è in corso la home lo rilegge (rifiniture 07)."""
            nonlocal timer
            if not in_corso:
                return
            if timer is None:
                with laterale:
                    timer = ui.timer(INTERVALLO_MATCHING_S, rileggi, immediate=False)
            else:
                timer.activate()

        def riprova(receipt_id: uuid.UUID) -> Clic:
            async def clic() -> None:
                try:
                    esito = await riprova_matching(user_id, receipt_id)
                except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
                    log.warning("Riprova del matching non riuscita: %s", type(errore).__name__)
                    ui.notify(TESTO_RIPROVA_NON_RIUSCITA, type="negative")
                    return
                ui.notify(messaggio_riprova(esito))
                await matching.refresh()
                segui()

            return clic

        with laterale:
            await matching()
        segui()
        return None
