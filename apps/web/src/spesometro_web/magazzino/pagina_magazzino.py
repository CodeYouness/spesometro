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
`ricalcolo-sparito`, `mostra-tutti`, `magazzino-prezzi` (`link-home` è nella cornice).
"""

import logging
import time
import uuid
from collections.abc import Callable
from datetime import date

from nicegui import ui
from spesometro_core import StatoJob, TipoDurata, TipoFeedback
from spesometro_core.guardrail import MESSAGGIO_SESSIONE_NON_VALIDA
from spesometro_core.magazzino import Scorta, StatoScorta, stima_provvisoria
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni, stato_del_job
from spesometro_db.conti import conto_attivo
from spesometro_db.magazzino import (
    EsitoScadenza,
    VoceMagazzino,
    accoda_ricalcolo,
    annulla_feedback,
    imposta_scadenza,
    registra_feedback,
    voci_magazzino,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.annulla import offri_annulla
from spesometro_web.badge import badge_non_rivisto
from spesometro_web.cornice import PREZZI, cornice
from spesometro_web.magazzino import testi
from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import confidenza, etichetta, link_azione, macchina, titolo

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
    """Il badge «stima provvisoria» (tratteggiato: è la macchina che non è sicura), nel
    contenitore corrente, al livello 0 o sotto i 3 acquisti del gruppo (`stima_provvisoria`)."""
    if stima_provvisoria(voce.stima.livello, voce.numero_acquisti, voce.numero_feedback):
        macchina(testi.TESTO_STIMA_PROVVISORIA).mark("stima-provvisoria")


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
        cornice(user_id)

        # Le notifiche partono da qui: il bottone premuto sparisce col ridisegno.
        avvisi = etichetta("Magazzino · stimato dagli scontrini")

        def avvisa(testo: str, tipo: str | None = None) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        with ui.row().classes("w-full items-end justify-between gap-4"):
            intestazione_titolo = ui.element("div")
            with ui.row().classes("items-center gap-3") as intestazione:
                ui.link("I tuoi prezzi", PREZZI).mark("magazzino-prezzi")
                stato_ricalcolo = ui.row().classes("items-center")
                link_azione(testi.TESTO_RICALCOLA_ORA, lambda: ricalcola_ora()).mark(
                    "ricalcola-ora"
                )

        # La riga «Annulla» dopo «È finito», sopra il registro (rifiniture 09b).
        area_annulla = ui.element("div").classes("w-full")

        @ui.refreshable
        async def contenuto() -> None:
            oggi = oggi_in_italia(orologio())
            righe = await calcola_dalle_voci(
                session_factory,
                user_id,
                lambda voci: testi.voci_in_ordine(voci, oggi=oggi),
                oggi=oggi,
            )
            intestazione_titolo.clear()
            with intestazione_titolo:
                titolo(testi.titolo_magazzino(righe, oggi=oggi) if righe else "Magazzino")
            if righe is None:
                ui.label(testi.TESTO_MAGAZZINO_NON_DISPONIBILE).mark("magazzino-non-disponibile")
            elif righe:
                legenda_confidenza()
                # Un solo contenitore con intestazioni e righe come figli diretti, in ordine.
                with ui.element("div").classes("sc-carta sc-registro w-full").mark("magazzino"):
                    for nome, della_sezione in testi.sezioni(righe, oggi=oggi):
                        with ui.element("div").classes("sc-intestazione"):
                            ui.label(nome.upper()).classes("sc-catena")
                            etichetta(str(len(della_sezione)))
                        nascoste = []
                        for i, (voce, adesso) in enumerate(della_sezione):
                            riga = mostra_voce(voce, adesso, oggi=oggi)
                            if nome == testi.TESTO_IN_CASA and i >= testi.RIGHE_VISIBILI_IN_CASA:
                                riga.classes("sc-nascosta")
                                nascoste.append(riga)
                        if nascoste:
                            mostra_tutti(nascoste, len(nascoste))
            else:
                ui.label(testi.TESTO_MAGAZZINO_VUOTO).mark("magazzino-vuoto")

        def mostra_tutti(nascoste: list[ui.element], quante: int) -> None:
            """«Mostra tutti» in fondo a «In casa»: scopre le righe oltre le prime 10 e sparisce."""

            def scopri() -> None:
                for riga in nascoste:
                    riga.classes(remove="sc-nascosta")
                fondo.delete()

            with ui.element("div").classes("sc-mostra-tutti") as fondo:
                link_azione(testi.testo_mostra_altre(quante), scopri).mark("mostra-tutti")

        def legenda_confidenza() -> None:
            with ui.row().classes("items-center gap-4 sc-legenda-magazzino"):
                etichetta("Confidenza della stima")
                for parola in ("alta", "media", "bassa"):
                    confidenza(parola)

        def mostra_voce(voce: VoceMagazzino, adesso: Scorta, *, oggi: date) -> ui.element:
            gruppo = voce.group_id
            livello = voce.stima.livello
            with (
                ui.element("div")
                .classes("sc-registro-riga sc-riga-magazzino")
                .mark(f"gruppo-{gruppo}") as riga
            ):
                with ui.column().classes("gap-0 min-w-0"):
                    ui.label(voce.nome_gruppo).classes("font-medium")
                    with ui.row().classes("items-center gap-x-3 gap-y-1"):
                        ui.label(testi.testo_stato(adesso.stato)).classes(
                            "sc-mono sc-secondario"
                        ).mark(f"stato-{gruppo}")
                        ui.label(
                            testi.testo_ultimo_acquisto(voce.stima.data_ultimo_acquisto)
                        ).classes("sc-mono sc-secondario")
                    with ui.row().classes("items-center gap-2"):
                        badge_stima_provvisoria(voce)
                        if voce.non_rivisto:
                            badge_non_rivisto()
                        if voce.non_lo_compri_piu:
                            etichetta(testi.TESTO_NON_LO_COMPRI_PIU).mark("non-lo-compri-piu")
                with ui.element("div").classes("sc-destra"):
                    if adesso.stato is StatoScorta.IN_CASA and adesso.residuo is not None:
                        ui.label(
                            testi.testo_quantita(
                                adesso.residuo,
                                voce.unita_base,
                                approssimata=testi.approssimata_al_livello(livello),
                            )
                        ).classes(
                            "sc-quantita-casa" + (" sc-quantita-incerta" if livello == 0 else "")
                        )
                with ui.element("div"):
                    confidenza(
                        voce.stima.livello_confidenza.value,
                        testi.testo_livello(livello, voce.stima.livello_confidenza),
                    ).mark(f"livello-{gruppo}")
                with ui.row().classes("items-center gap-2 sc-azioni-magazzino"):
                    if con_e_finito(adesso, voce.stima.data_ultimo_acquisto, oggi=oggi):
                        link_azione(testi.TESTO_E_FINITO, lambda v=voce: e_finito(v)).mark(
                            f"e-finito-{gruppo}"
                        )
                    if voce.tipo_durata is TipoDurata.SCADENZA_REALE:
                        scadenza = voce.stima.scadenza_reale
                        campo = (
                            ui.date_input(
                                testi.TESTO_SCADE_IL,
                                value=scadenza.isoformat() if scadenza is not None else "",
                            )
                            .props("dense outlined")
                            .classes("sc-campo-scadenza")
                            .mark(f"scadenza-{gruppo}")
                        )
                        link_azione(
                            testi.TESTO_SALVA, lambda v=voce, c=campo: salva_scadenza(v, c.value)
                        ).mark(f"salva-scadenza-{gruppo}")
            return riga

        async def ricalcola_e_ridisegna() -> None:
            # Non solleva (salvo `CancelledError`): se fallisce si ridisegna quello che c'è.
            await ricalcola_magazzino_dopo(session_factory, user_id, oggi_in_italia(orologio()))
            await contenuto.refresh()

        async def e_finito(voce: VoceMagazzino) -> None:
            """«È finito» (ADR 0029, punto 1): il feedback in una transazione propria, poi il
            ricalcolo, che dà il gruppo per «probabilmente finito» da oggi. Per 10 secondi
            «Annulla» (rifiniture 09b) lo cancella e ricalcola."""
            try:
                async with session_factory() as session, session.begin():
                    feedback_id = await registra_feedback(
                        session,
                        user_id=user_id,
                        group_id=voce.group_id,
                        tipo=TipoFeedback.FINITO,
                        oggi=oggi_in_italia(orologio()),
                    )
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("«È finito» non salvato: %s", type(errore).__name__)
                feedback_id = None
            if feedback_id is None:
                avvisa(testi.TESTO_NON_SALVATO, "negative")
                return
            await ricalcola_e_ridisegna()

            async def annulla() -> None:
                try:
                    async with session_factory() as session, session.begin():
                        await annulla_feedback(session, user_id=user_id, feedback_id=feedback_id)
                except _ERRORI_DEL_DATABASE as errore:
                    log.warning("«È finito» non annullato: %s", type(errore).__name__)
                    avvisa(testi.TESTO_NON_SALVATO, "negative")
                    return
                await ricalcola_e_ridisegna()

            offri_annulla(
                area_annulla,
                testi.testo_segnato_finito(voce.nome_gruppo),
                annulla,
                marker="annulla-finito",
            )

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
                    if not await session.scalar(select(conto_attivo(user_id))):
                        avvisa(MESSAGGIO_SESSIONE_NON_VALIDA, "negative")
                        return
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
