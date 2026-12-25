"""Pagina `/offerte`: le offerte valide oggi (Europe/Rome), divise per catena, con «non è questo».

Di default solo le offerte abbinate a un gruppo; l'interruttore «tutte» mostra anche le non
mappate. Per offerta: testo con marca, prezzo della confezione, prezzo unitario con unità o «—»,
condizione, validità, gruppo e confidenza. «Non è questo» stacca l'offerta dal gruppo
(`stacca_offerta`): resta visibile sotto «tutte» come non mappata. Sola lettura per il resto.
Sulle offerte abbinate il verdetto (ADR 0024): etichetta con scarto e prezzo di riferimento,
confezione, «il più basso tra le catene», «abbinamento automatico», sconto dichiarato.

Selettori per i test: `offerte-tutte` (interruttore), `offerte-<catena>`, `offerta-<id>`,
`gruppo-offerta-<id>`, `non-e-questo-<id>`, `offerte-vuote`, `offerte-non-disponibili`,
`verdetto-<id>`, `confezione-<id>`, `piu-bassa-<id>`, `abbinamento-automatico-<id>`, `sconto-<id>`.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.verdetti import OffertaConVerdetto, offerte_con_verdetto
from spesometro_db.volantini import OffertaLetta, ripristina_offerta, stacca_offerta
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.annulla import offri_annulla
from spesometro_web.cornice import cornice
from spesometro_web.orologio import Orologio
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import etichetta, link_azione, macchina, titolo
from spesometro_web.stile.componenti import verdetto as componente_verdetto
from spesometro_web.volantini.testi import (
    NESSUN_VALORE,
    TESTO_ABBINAMENTO_AUTOMATICO,
    TESTO_PIU_BASSA,
    euro,
    nome_catena,
    offerte_per_catena,
    testo_con_marca,
    testo_condizione,
    testo_confezione,
    testo_confidenza,
    testo_prezzo_unitario,
    testo_sconto_dichiarato,
    testo_validita,
    testo_verdetto,
)

TESTO_STACCATA = "Offerta staccata dal gruppo."
TESTO_NON_STACCATA = "Offerta non staccata: riprova tra poco."
TESTO_NON_RIPRISTINATA = "Offerta non ripristinata: riprova tra poco."
TESTO_CAMBIATA = "Offerta non ripristinata: nel frattempo è cambiata."

log = logging.getLogger(__name__)

PERCORSO_OFFERTE = "/offerte"
TESTO_VUOTE = "Nessuna offerta valida oggi."
TESTO_VUOTE_MAPPATE = "Nessuna offerta valida oggi abbinata ai tuoi gruppi."
TESTO_NON_DISPONIBILI = "Offerte non disponibili: riprova tra poco."


def mostra_verdetto(con_verdetto: OffertaConVerdetto) -> None:
    """Sotto la riga: la frase del verdetto, «il più basso tra le catene», lo sconto dichiarato e
    «abbinamento automatico» (tratteggiato: è un dato della macchina)."""
    offerta, verdetto = con_verdetto.offerta, con_verdetto.verdetto
    with ui.row().classes("items-center gap-x-3 gap-y-1 sc-riga-dettagli"):
        if verdetto is not None:
            ui.label(testo_verdetto(verdetto)).classes("text-sm sc-secondario").mark(
                f"verdetto-{offerta.id}"
            )
        if con_verdetto.piu_bassa_tra_le_catene:
            etichetta(TESTO_PIU_BASSA).mark(f"piu-bassa-{offerta.id}")
        sconto = testo_sconto_dichiarato(offerta.sconto_dichiarato)
        if sconto:
            etichetta(sconto).mark(f"sconto-{offerta.id}")
        if verdetto is not None and verdetto.abbinamento_automatico:
            macchina(TESTO_ABBINAMENTO_AUTOMATICO).mark(f"abbinamento-automatico-{offerta.id}")


def mostra_offerta(
    offerta: OffertaLetta,
    *,
    stacca: Callable[[], Awaitable[None]],
    con_verdetto: OffertaConVerdetto | None = None,
    validita_comune: str | None = None,
) -> None:
    """Una riga di registro (DESIGN.md, «Riga di registro»): prodotto con gruppo, prezzo, prezzo
    per unità, verdetto; sotto i dettagli del verdetto."""
    with (
        ui.element("div").classes("sc-registro-riga sc-riga-offerta").mark(f"offerta-{offerta.id}")
    ):
        with ui.column().classes("gap-1 min-w-0"):
            ui.label(testo_con_marca(offerta.testo_grezzo, offerta.marca)).classes("font-medium")
            with ui.row().classes("items-center gap-x-3 gap-y-0"):
                gruppo = offerta.nome_gruppo or "Non mappata"
                ui.label(f"Gruppo: {gruppo}").classes("sc-mono sc-secondario").mark(
                    f"gruppo-offerta-{offerta.id}"
                )
                if offerta.group_id is not None:
                    ui.label(f"confidenza {testo_confidenza(offerta.confidenza)}").classes(
                        "sc-mono sc-secondario"
                    )
                    link_azione("Non è questo", stacca).mark(f"non-e-questo-{offerta.id}")
            condizione = testo_condizione(
                offerta.condizione, offerta.quantita_minima, offerta.limite_pezzi
            )
            if condizione != NESSUN_VALORE:
                ui.label(condizione).classes("sc-mono sc-secondario")
            if offerta.validita_da and offerta.validita_a:
                validita = testo_validita(offerta.validita_da, offerta.validita_a)
                if validita != validita_comune:
                    ui.label(validita).classes("sc-mono sc-secondario")
            if offerta.pagina is not None:
                ui.label(f"volantino, pagina {offerta.pagina}").classes("sc-mono sc-secondario")
        prezzo = euro(offerta.prezzo_confezione) if offerta.prezzo_confezione is not None else "—"
        ui.label(prezzo).classes("sc-prezzo-riga sc-destra")
        with ui.column().classes("gap-0 items-end sc-destra"):
            ui.label(testo_prezzo_unitario(offerta.prezzo_unitario, offerta.unita)).classes(
                "sc-mono"
            )
            confezione = testo_confezione(offerta.confezione_quantita, offerta.confezione_unita)
            if confezione:
                ui.label(f"per {confezione}").classes("sc-mono sc-secondario").mark(
                    f"confezione-{offerta.id}"
                )
        with ui.element("div"):
            if con_verdetto is not None and con_verdetto.verdetto is not None:
                componente_verdetto(con_verdetto.verdetto)
        if con_verdetto is not None:
            mostra_verdetto(con_verdetto)


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_OFFERTE)
    async def pagina_offerte() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        titolo("Offerte")
        stato = {"tutte": False}
        interruttore = ui.switch("Tutte, anche quelle non abbinate").mark("offerte-tutte")
        # La riga «Annulla» dopo «Non è questo», in cima all'elenco (rifiniture 09b).
        area_annulla = ui.element("div").classes("w-full")
        area = ui.column().classes("w-full gap-6")
        avvisi = ui.element("div")

        def avvisa(testo: str, tipo: str) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        async def disegna() -> None:
            oggi = oggi_in_italia(orologio())
            try:
                lette = await offerte_con_verdetto(session_factory, user_id=user_id, oggi=oggi)
            except (SQLAlchemyError, OSError) as errore:
                log.warning("Offerte non lette: %s", type(errore).__name__)
                area.clear()
                with area:
                    ui.label(TESTO_NON_DISPONIBILI).mark("offerte-non-disponibili")
                return
            area.clear()
            verdetti = {v.offerta.id: v for v in lette}
            with area:
                divise = offerte_per_catena([v.offerta for v in lette], tutte=stato["tutte"])
                if not divise:
                    testo = TESTO_VUOTE if stato["tutte"] else TESTO_VUOTE_MAPPATE
                    ui.label(testo).mark("offerte-vuote")
                for catena, della_catena in divise:
                    with ui.element("section").classes("sc-carta").mark(f"offerte-{catena}"):
                        with ui.element("div").classes("sc-intestazione"):
                            ui.label(nome_catena(catena).upper()).classes("sc-catena")
                            quante = len(della_catena)
                            validite = {
                                testo_validita(o.validita_da, o.validita_a)
                                for o in della_catena
                                if o.validita_da and o.validita_a
                            }
                            comune = validite.pop() if len(validite) == 1 else None
                            conteggio = f"{quante} {'offerta' if quante == 1 else 'offerte'}"
                            etichetta(f"{conteggio} · {comune}" if comune else conteggio)
                        for offerta in della_catena:
                            mostra_offerta(
                                offerta,
                                stacca=_stacca(offerta.id),
                                con_verdetto=verdetti.get(offerta.id),
                                validita_comune=comune,
                            )

        def _stacca(offer_id: uuid.UUID) -> Callable[[], Awaitable[None]]:
            async def stacca() -> None:
                try:
                    staccata = await stacca_offerta(
                        session_factory, user_id=user_id, offer_id=offer_id
                    )
                except (SQLAlchemyError, OSError) as errore:
                    log.warning("Offerta non staccata: %s", type(errore).__name__)
                    avvisa(TESTO_NON_STACCATA, "negative")
                    return
                await disegna()
                if staccata is None:
                    return

                async def annulla() -> None:
                    try:
                        ripristinata = await ripristina_offerta(
                            session_factory, user_id=user_id, staccata=staccata
                        )
                    except (SQLAlchemyError, OSError) as errore:
                        log.warning("Offerta non ripristinata: %s", type(errore).__name__)
                        avvisa(TESTO_NON_RIPRISTINATA, "negative")
                        return
                    if not ripristinata:
                        avvisa(TESTO_CAMBIATA, "warning")
                    await disegna()

                offri_annulla(area_annulla, TESTO_STACCATA, annulla, marker="annulla-staccata")

            return stacca

        async def cambia() -> None:
            stato["tutte"] = bool(interruttore.value)
            await disegna()

        interruttore.on_value_change(cambia)
        await disegna()
        return None
