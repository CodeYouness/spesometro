"""Pagina `/magazzino`: per ogni gruppo comprato, cosa c'è in casa e quanto è affidabile la stima.

Utente dalla sessione e mai dall'URL. All'apertura il ricalcolo del magazzino
(`ricalcola_magazzino_dopo`, idempotente), poi le voci da `voci_magazzino`; stato e
residuo da `scorta` con oggi = `oggi_in_italia(orologio())`. Una riga per gruppo: nome, stato,
livello e confidenza («livello 2 · alta»), residuo «in casa» (livelli 1 e 2; con «≈» solo al
livello 1), «stima provvisoria» al livello 0 o sotto i 3 acquisti (`stima_provvisoria`,
decisione 2 del 3/12), «non lo compri più», data dell'ultimo acquisto e badge «non rivisto».
Ordine e testi in `testi.py`. Col database giù o con un errore sui dati un messaggio, non un
errore.

Azioni (ADR 0029), ognuna in una transazione propria, poi ricalcolo e ridisegno del contenuto
(`ui.refreshable`); col database giù un avviso e la pagina resta com'è:
- «È finito» sulle voci «in casa» o «consumo non ancora stimabile», tranne quelle comprate oggi
  (un feedback del giorno dell'ultimo acquisto riguarda la scorta di prima e non toccherebbe
  quella nuova: ADR 0029, precisazione del 6/12): `segna_feedback` `FINITO`.
- «Scade il» (`ui.date_input`, AAAA-MM-GG) e «Salva» sui gruppi `scadenza_reale`:
  `imposta_scadenza`; vuoto (`''` in NiceGUI 4.0) la toglie, una data non valida non scrive.
- «Ricalcola ora» in alto: `accoda_ricalcolo` (un solo `Job` aperto per utente); un timer rilegge
  lo stato del `Job` (`stato_del_job`) e a `Job` chiuso ridisegna; dopo
  `ATTESA_MASSIMA_RICALCOLO_S` si ferma e dice di ricaricare tra poco. Se il `Job` non si trova
  più si ferma con un errore.

Selettori per i test: `magazzino` (contenitore, figli in ordine), `magazzino-vuoto`,
`magazzino-non-disponibile`, `gruppo-<id>`, `stato-<id>`, `livello-<id>`, `e-finito-<id>`,
`scadenza-<id>`, `salva-scadenza-<id>` (id del gruppo), `stima-provvisoria`, `non-rivisto`
(badge), `non-lo-compri-piu`, `ricalcola-ora`, `ricalcolo-in-corso`, `ricalcolo-lento`,
`ricalcolo-sparito`, `link-home`.
"""

import logging
import time
import uuid
from collections.abc import Callable
from datetime import date

from nicegui import ui
from spesometro_core import StatoJob, TipoDurata, TipoFeedback
from spesometro_core.magazzino import Scorta, StatoScorta, stima_provvisoria
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni, stato_del_job
from spesometro_db.magazzino import (
    EsitoScadenza,
    VoceMagazzino,
    accoda_ricalcolo,
    imposta_scadenza,
    segna_feedback,
    voci_magazzino,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.demo import fascia_demo
from spesometro_web.magazzino import testi
from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.sessione import utente_corrente_id

log = logging.getLogger(__name__)

PERCORSO_MAGAZZINO = "/magazzino"


# Database giù (`SQLAlchemyError`, `OSError`) o dati che il calcolo non regge: un `Decimal` non
# valido, una data fuori scala (`ArithmeticError`, anche `OverflowError`), un valore fuori dagli
# enum (`ValueError`). Non `Exception`: `CancelledError` e gli errori di programma salgono.
_ERRORI_DELLA_PAGINA = (SQLAlchemyError, OSError, ArithmeticError, ValueError)
# Le scritture delle azioni: solo il database giù. Non `Exception`: `CancelledError` sale.
_ERRORI_DEL_DATABASE = (SQLAlchemyError, OSError)

# «Ricalcola ora»: ogni quanto si rilegge il `Job` e dopo quanto si smette di aspettarlo.
INTERVALLO_RICALCOLO_S = 1.0
ATTESA_MASSIMA_RICALCOLO_S = 15.0
_IN_CORSO = frozenset({StatoJob.PENDING, StatoJob.RUNNING})

# Le voci su cui ha senso «È finito»: non quelle già «probabilmente finito».
_STATI_CON_E_FINITO = frozenset({StatoScorta.IN_CASA, StatoScorta.NON_STIMABILE})


async def calcola_dalle_voci[T](
    session_factory: FabbricaSessioni,
    user_id: uuid.UUID,
    calcola: Callable[[list[VoceMagazzino]], T],
    *,
    oggi: date,
) -> T | None:
    """Ricalcolo, lettura e calcolo puro di una pagina del magazzino, nella stessa protezione.

    Prima il ricalcolo (idempotente, `ricalcola_magazzino_dopo`): rimedia a un ricalcolo fallito
    dopo il matching e alle righe abbinate prima del magazzino; se fallisce si legge quello che
    c'è. Poi le voci (`voci_magazzino`) e `calcola` su di esse. `None` col database giù o con un
    errore sui dati: la pagina dice «non disponibile» (nel log solo il tipo).
    """
    await ricalcola_magazzino_dopo(session_factory, user_id, oggi)
    try:
        async with session_factory() as session:
            voci = await voci_magazzino(session, user_id=user_id)
        return calcola(voci)
    except _ERRORI_DELLA_PAGINA as errore:
        # Solo il tipo: il messaggio potrebbe portare righe degli scontrini.
        log.warning("Magazzino non letto: %s", type(errore).__name__)
        return None


def badge_stima_provvisoria(voce: VoceMagazzino) -> None:
    """Il badge «stima provvisoria», nel contenitore corrente, al livello 0 o sotto i 3
    acquisti del gruppo (`stima_provvisoria`)."""
    if stima_provvisoria(voce.stima.livello, voce.numero_acquisti, voce.numero_feedback):
        ui.badge(testi.TESTO_STIMA_PROVVISORIA, color="grey").props("outline").mark(
            "stima-provvisoria"
        )


def con_e_finito(adesso: Scorta, data_ultimo_acquisto: date, *, oggi: date) -> bool:
    """Vero se la voce mostra «È finito»: «in casa» o «consumo non ancora stimabile», e non
    comprata oggi (il feedback riguarderebbe la scorta di prima, senza effetto su questa)."""
    return adesso.stato in _STATI_CON_E_FINITO and data_ultimo_acquisto < oggi


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_MAGAZZINO)
    async def pagina_magazzino() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        fascia_demo(user_id)

        # Le notifiche partono da qui: il bottone premuto sparisce col ridisegno.
        avvisi = ui.label("Magazzino").classes("text-2xl")

        def avvisa(testo: str, tipo: str | None = None) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        ui.link("Home", "/").mark("link-home")
        with ui.row().classes("items-center") as intestazione:
            ui.button(testi.TESTO_RICALCOLA_ORA, on_click=lambda: ricalcola_ora()).mark(
                "ricalcola-ora"
            )
            stato_ricalcolo = ui.row().classes("items-center")

        @ui.refreshable
        async def contenuto() -> None:
            oggi = oggi_in_italia(orologio())
            righe = await calcola_dalle_voci(
                session_factory,
                user_id,
                lambda voci: testi.voci_in_ordine(voci, oggi=oggi),
                oggi=oggi,
            )
            if righe is None:
                ui.label(testi.TESTO_MAGAZZINO_NON_DISPONIBILE).mark("magazzino-non-disponibile")
            elif righe:
                with ui.column().mark("magazzino"):
                    for voce, adesso in righe:
                        mostra_voce(voce, adesso, oggi=oggi)
            else:
                ui.label(testi.TESTO_MAGAZZINO_VUOTO).mark("magazzino-vuoto")

        def mostra_voce(voce: VoceMagazzino, adesso: Scorta, *, oggi: date) -> None:
            gruppo = voce.group_id
            with ui.card().mark(f"gruppo-{gruppo}"):
                with ui.row().classes("items-center"):
                    ui.label(voce.nome_gruppo).classes("text-bold")
                    ui.label(testi.testo_stato(adesso.stato)).mark(f"stato-{gruppo}")
                    if adesso.stato is StatoScorta.IN_CASA and adesso.residuo is not None:
                        ui.label(
                            testi.testo_quantita(
                                adesso.residuo,
                                voce.unita_base,
                                approssimata=testi.approssimata_al_livello(voce.stima.livello),
                            )
                        )
                    ui.label(
                        testi.testo_livello(voce.stima.livello, voce.stima.livello_confidenza)
                    ).classes("text-caption").mark(f"livello-{gruppo}")
                    badge_stima_provvisoria(voce)
                    if voce.non_rivisto:
                        badge_non_rivisto()
                    if voce.non_lo_compri_piu:
                        ui.badge(testi.TESTO_NON_LO_COMPRI_PIU, color="grey").props("outline").mark(
                            "non-lo-compri-piu"
                        )
                ui.label(testi.testo_ultimo_acquisto(voce.stima.data_ultimo_acquisto)).classes(
                    "text-caption"
                )
                with ui.row().classes("items-center"):
                    if con_e_finito(adesso, voce.stima.data_ultimo_acquisto, oggi=oggi):
                        ui.button(
                            testi.TESTO_E_FINITO, on_click=lambda g=gruppo: e_finito(g)
                        ).props("flat dense").mark(f"e-finito-{gruppo}")
                    if voce.tipo_durata is TipoDurata.SCADENZA_REALE:
                        scadenza = voce.stima.scadenza_reale
                        campo = ui.date_input(
                            testi.TESTO_SCADE_IL,
                            value=scadenza.isoformat() if scadenza is not None else "",
                        ).mark(f"scadenza-{gruppo}")
                        ui.button(
                            testi.TESTO_SALVA,
                            on_click=lambda v=voce, c=campo: salva_scadenza(v, c.value),
                        ).props("flat dense").mark(f"salva-scadenza-{gruppo}")

        async def ricalcola_e_ridisegna() -> None:
            # Non solleva (salvo `CancelledError`): se fallisce si ridisegna quello che c'è.
            await ricalcola_magazzino_dopo(session_factory, user_id, oggi_in_italia(orologio()))
            await contenuto.refresh()

        async def e_finito(group_id: uuid.UUID) -> None:
            """«È finito» (ADR 0029, punto 1): il feedback in una transazione propria, poi il
            ricalcolo, che dà il gruppo per «probabilmente finito» da oggi."""
            try:
                async with session_factory() as session, session.begin():
                    scritto = await segna_feedback(
                        session,
                        user_id=user_id,
                        group_id=group_id,
                        tipo=TipoFeedback.FINITO,
                        oggi=oggi_in_italia(orologio()),
                    )
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("«È finito» non salvato: %s", type(errore).__name__)
                scritto = False
            if not scritto:
                avvisa(testi.TESTO_NON_SALVATO, "negative")
                return
            await ricalcola_e_ridisegna()

        async def salva_scadenza(voce: VoceMagazzino, testo: str) -> None:
            """La scadenza dell'ultimo acquisto (ADR 0029, punto 4); vuota la toglie."""
            try:
                scadenza = testi.data_della_scadenza(testo or "")
            except ValueError:
                avvisa(testi.TESTO_DATA_NON_VALIDA, "warning")
                return
            try:
                async with session_factory() as session, session.begin():
                    esito = await imposta_scadenza(
                        session, user_id=user_id, group_id=voce.group_id, scadenza=scadenza
                    )
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Scadenza non salvata: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_SALVATO, "negative")
                return
            if esito is not EsitoScadenza.SALVATA:
                avvisa(
                    testi.testo_esito_scadenza(esito, voce.stima.data_ultimo_acquisto), "warning"
                )
                return
            avvisa(testi.TESTO_SCADENZA_SALVATA if scadenza else testi.TESTO_SCADENZA_TOLTA)
            await ricalcola_e_ridisegna()

        timer: ui.timer | None = None

        def mostra_stato_ricalcolo(testo: str | None, marker: str = "") -> None:
            stato_ricalcolo.clear()
            if testo is not None:
                with stato_ricalcolo:
                    ui.label(testo).mark(marker)

        async def ricalcola_ora() -> None:
            """«Ricalcola ora» (ADR 0029, punto 6): accoda il `Job` (o ritrova quello aperto) e
            avvia il timer che aspetta che si chiuda."""
            nonlocal timer
            try:
                async with session_factory() as session, session.begin():
                    job_id = await accoda_ricalcolo(
                        session, user_id=user_id, giorno=oggi_in_italia(orologio())
                    )
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Ricalcolo non accodato: %s", type(errore).__name__)
                avvisa(testi.TESTO_RICALCOLO_NON_ACCODATO, "negative")
                return
            mostra_stato_ricalcolo(testi.TESTO_RICALCOLO_IN_CORSO, "ricalcolo-in-corso")
            if timer is not None:
                timer.cancel()
            inizio = time.monotonic()

            async def controlla() -> None:
                # Solo il database giù: `CancelledError` (pagina chiusa) sale sempre.
                stato: StatoJob | None
                try:
                    async with session_factory() as session:
                        stato = await stato_del_job(session, job_id=job_id, user_id=user_id)
                except _ERRORI_DEL_DATABASE as errore:
                    log.warning("Stato del ricalcolo non letto: %s", type(errore).__name__)
                    stato = StatoJob.PENDING  # si riprova al prossimo giro
                if stato is None:
                    # `Job` sparito (o non dell'utente): niente da aspettare, e nulla è fatto.
                    questo.cancel()
                    mostra_stato_ricalcolo(testi.TESTO_RICALCOLO_SPARITO, "ricalcolo-sparito")
                    avvisa(testi.TESTO_RICALCOLO_SPARITO, "negative")
                    return
                if stato in _IN_CORSO:
                    if time.monotonic() - inizio >= ATTESA_MASSIMA_RICALCOLO_S:
                        questo.cancel()
                        mostra_stato_ricalcolo(testi.TESTO_RICALCOLO_LENTO, "ricalcolo-lento")
                    return
                questo.cancel()
                mostra_stato_ricalcolo(None)
                if stato is StatoJob.FAILED:
                    avvisa(testi.TESTO_RICALCOLO_FALLITO, "negative")
                else:
                    avvisa(testi.TESTO_RICALCOLO_FATTO, "positive")
                await contenuto.refresh()

            with intestazione:
                questo = ui.timer(INTERVALLO_RICALCOLO_S, controlla, immediate=False)
            timer = questo

        await contenuto()
        return None
