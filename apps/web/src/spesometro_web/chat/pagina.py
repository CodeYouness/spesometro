"""Pagina `/chat` (ADR 0031): la conversazione aperta dell'utente con la chat sui dati.

Utente dalla sessione, mai dall'URL. Messaggi della conversazione aperta (domanda in nero a destra,
risposta su carta tratteggiata con le «Fonti» a piede, errori in grigio), campo di testo (al più
`LUNGHEZZA_MASSIMA_DOMANDA` caratteri, controllati anche lato server) con invio da tastiera e
«Chiedi», «Nuova conversazione». A conversazione vuota, tre domande d'esempio cliccabili. Durante
la risposta campo e pulsanti disabilitati e «Sto cercando…»; nessuno streaming.

La risposta (`rispondi`) gira in un task di NiceGUI (`background_tasks`) atteso con
`asyncio.shield`: se l'utente lascia la pagina, la risposta si calcola e si salva comunque; la
ritrova alla prossima apertura. Prima del modello i limiti della chat (ADR 0030, 0031: tetti di
spesa e domande al giorno): una domanda rifiutata non si salva e il messaggio
compare come avviso. Qui, non in `rispondi` (l'eval fa molte domande di fila), i due limiti in
memoria (S5-12): al più `DOMANDE_MINUTO` domande al minuto per utente, demo esclusa, e una
risposta alla volta per utente (per la demo, che più persone usano insieme, per sessione del
browser), che vale anche riaprendo la pagina. `CancelledError` sale sempre. Col
database giù un messaggio, non un errore. Senza provider (manca `MISTRAL_API_KEY`)
la pagina dice «Chat non configurata».

Selettori per i test: `chat-messaggi` (contenitore, figli in ordine), `messaggio-utente`,
`messaggio-risposta`, `messaggio-errore`, `fonti`, `chat-vuota`, `esempio-0`..`esempio-2`,
`domanda`, `chiedi`, `nuova-conversazione`, `sto-cercando`, `chat-non-configurata`,
`chat-non-disponibile` (`link-home` è nella cornice).
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import date

from nicegui import app, background_tasks, ui
from spesometro_core import RuoloChat
from spesometro_core.chat import LUNGHEZZA_MASSIMA_DOMANDA, senza_grassetto
from spesometro_core.guardrail import DOMANDE_MINUTO, FINESTRA_DOMANDE
from spesometro_core.provider.chat import Incorporatore, ProviderChat
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.chat import MessaggioSalvato, archivia_conversazione, messaggi_aperti
from spesometro_db.chat_risposta import (
    DomandaNonValida,
    Rifiutata,
    Risposto,
    StrumentiChat,
    rispondi,
)
from spesometro_db.coda import FabbricaSessioni
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.chat import testi
from spesometro_web.consumo_modello import riga_consumo
from spesometro_web.cornice import cornice
from spesometro_web.demo import e_account_demo
from spesometro_web.finestra import FinestraScorrevole
from spesometro_web.guardrail import limiti_di
from spesometro_web.orologio import Orologio
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import bottone_primario, etichetta, link_azione, titolo

log = logging.getLogger(__name__)

PERCORSO_CHAT = "/chat"

# Database giù. Non `Exception`: `CancelledError` e gli errori di programma salgono.
_ERRORI_DEL_DATABASE = (SQLAlchemyError, OSError)


@dataclass(frozen=True, slots=True)
class _Avviso:
    testo: str
    tipo: str


def mostra_messaggio(messaggio: MessaggioSalvato) -> None:
    """Un messaggio nel contenitore corrente: domanda in un blocco nero a destra (scritta da te),
    risposta su carta tratteggiata (scritta dalla macchina) con le «Fonti» a piede, errori in
    grigio."""
    if messaggio.ruolo is RuoloChat.UTENTE:
        with ui.element("div").classes("sc-domanda").mark("messaggio-utente"):
            ui.label(messaggio.testo)
        return
    if messaggio.errore:
        with ui.element("div").classes("sc-risposta sc-risposta-errore").mark("messaggio-errore"):
            ui.label(messaggio.testo).classes("sc-risposta-testo")
        return
    with ui.element("div").classes("sc-risposta").mark("messaggio-risposta"):
        ui.label(senza_grassetto(messaggio.testo)).classes("sc-risposta-testo")
        ui.label(testi.riga_delle_fonti(messaggio.fonti)).classes("sc-fonti sc-mono").mark("fonti")
        # Modello e costo (la chat non salva la durata; rifiniture 05).
        riga_consumo(messaggio.modello, None, messaggio.costo_usd, marker="consumo-risposta")


def registra(
    *,
    session_factory: FabbricaSessioni,
    orologio: Orologio,
    provider: ProviderChat | None,
    incorporatore: Incorporatore | None,
) -> None:
    al_minuto: FinestraScorrevole[uuid.UUID] = FinestraScorrevole(DOMANDE_MINUTO, FINESTRA_DOMANDE)
    risposte_in_corso: set[str] = set()

    @ui.page(PERCORSO_CHAT)
    async def pagina_chat() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        demo = e_account_demo(user_id)
        chi_chiede = str(app.storage.browser["id"] if demo else user_id)

        # Le notifiche partono da qui: i bottoni possono sparire col ridisegno.
        avvisi = titolo(testi.TITOLO)

        def avvisa(testo: str, tipo: str | None = None) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        if provider is None:
            ui.label(testi.TESTO_NON_CONFIGURATA).mark("chat-non-configurata")
            return None
        etichetta(testi.TESTO_SOLA_LETTURA).classes("sc-sola-lettura")

        try:
            async with session_factory() as session:
                messaggi = await messaggi_aperti(session, user_id=user_id)
        except _ERRORI_DEL_DATABASE as errore:
            log.warning("Chat non letta: %s", type(errore).__name__)
            ui.label(testi.TESTO_NON_DISPONIBILE).mark("chat-non-disponibile")
            return None

        elenco = ui.column().classes("sc-chat gap-4").mark("chat-messaggi")
        esempi = ui.column().classes("sc-chat gap-2").mark("chat-vuota")

        def mostra_esempi() -> None:
            esempi.clear()
            with esempi:
                ui.label(testi.TESTO_CONVERSAZIONE_VUOTA).classes("sc-secondario")
                with ui.row().classes("gap-2"):
                    for i, esempio in enumerate(testi.DOMANDE_DI_ESEMPIO):
                        link_azione(esempio, lambda e=esempio: chiedi(e)).mark(f"esempio-{i}")

        with elenco:
            for messaggio in messaggi:
                mostra_messaggio(messaggio)
        if not messaggi:
            mostra_esempi()

        attesa = ui.row().classes("items-center sc-mono")
        with ui.row().classes("items-start no-wrap sc-chat sc-campo-chat gap-2"):
            campo = (
                ui.input(placeholder=testi.TESTO_SEGNAPOSTO)
                .props(f"maxlength={LUNGHEZZA_MASSIMA_DOMANDA} counter outlined")
                .classes("grow")
                .on("keydown.enter", lambda: chiedi(campo.value))
                .mark("domanda")
            )
            pulsante = (
                bottone_primario(testi.TESTO_CHIEDI, lambda: chiedi(campo.value))
                .classes("sc-chiedi")
                .mark("chiedi")
            )
        nuova = link_azione(testi.TESTO_NUOVA_CONVERSAZIONE, lambda: nuova_conversazione()).mark(
            "nuova-conversazione"
        )
        in_corso = False

        def occupato(si: bool) -> None:
            nonlocal in_corso
            in_corso = si
            for elemento in (campo, pulsante, nuova, *esempi.descendants()):
                if isinstance(elemento, ui.input | ui.button):
                    elemento.set_enabled(not si)
            attesa.clear()
            if si:
                with attesa:
                    ui.spinner(size="sm")
                    ui.label(testi.TESTO_STO_CERCANDO).mark("sto-cercando")

        async def chiedi(testo: str) -> None:
            # Input svuotato = '' in NiceGUI 4.0, mai `None`.
            domanda = (testo or "").strip()
            if in_corso or not domanda:
                return
            if len(domanda) > LUNGHEZZA_MASSIMA_DOMANDA:
                avvisa(testi.TESTO_TROPPO_LUNGA, "warning")
                return
            if chi_chiede in risposte_in_corso:
                avvisa(testi.TESTO_GIA_IN_CORSO, "warning")
                return
            if not demo and not al_minuto.ammetti(user_id, orologio()):
                avvisa(testi.TESTO_TROPPE_AL_MINUTO, "warning")
                return
            occupato(True)
            risposte_in_corso.add(chi_chiede)
            oggi = oggi_in_italia(orologio())
            # Un task di NiceGUI, non legato al client: se l'utente lascia la pagina la risposta
            # si salva lo stesso. `shield`: la cancellazione di questo handler non lo ferma.
            lavoro = background_tasks.create(
                _rispondi(domanda, user_id=user_id, oggi=oggi), name="chat"
            )
            # Alla fine del task, non dell'handler: la risposta continua anche a pagina lasciata.
            lavoro.add_done_callback(lambda _: risposte_in_corso.discard(chi_chiede))
            try:
                esito = await asyncio.shield(lavoro)
            finally:
                occupato(False)
            if isinstance(esito, _Avviso):
                avvisa(esito.testo, esito.tipo)
                return
            campo.set_value("")
            esempi.clear()
            with elenco:
                mostra_messaggio(esito.domanda)
                mostra_messaggio(esito.risposta)

        async def _rispondi(domanda: str, *, user_id: uuid.UUID, oggi: date) -> Risposto | _Avviso:
            """`rispondi`, con gli errori attesi resi come avvisi: il task non solleva mai per
            loro, anche se nessuno lo aspetta più (pagina lasciata)."""
            assert provider is not None
            try:
                esito = await rispondi(
                    session_factory,
                    user_id=user_id,
                    domanda=domanda,
                    provider=provider,
                    strumenti=StrumentiChat(
                        session_factory, user_id=user_id, oggi=oggi, incorporatore=incorporatore
                    ),
                    orologio=orologio,
                    oggi=oggi,
                    limiti=limiti_di(user_id),
                    demo=demo,
                )
            except DomandaNonValida:
                return _Avviso(testi.TESTO_TROPPO_LUNGA, "warning")
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Domanda non salvata: %s", type(errore).__name__)
                return _Avviso(testi.TESTO_NON_SALVATA, "negative")
            if isinstance(esito, Rifiutata):
                return _Avviso(esito.messaggio, "warning")
            return esito

        async def nuova_conversazione() -> None:
            if in_corso:
                return
            try:
                async with session_factory() as session, session.begin():
                    await archivia_conversazione(session, user_id=user_id, adesso=orologio())
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Conversazione non archiviata: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_ARCHIVIATA, "negative")
                return
            elenco.clear()
            mostra_esempi()

        return None
