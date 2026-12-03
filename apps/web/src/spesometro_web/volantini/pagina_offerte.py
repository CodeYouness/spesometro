"""Pagina `/offerte`: le offerte valide oggi (Europe/Rome), divise per catena, con «non è questo».

Di default solo le offerte abbinate a un gruppo; l'interruttore «tutte» mostra anche le non
mappate. Per offerta: testo con marca, prezzo della confezione, prezzo unitario con unità o «—»,
condizione, validità, gruppo e confidenza. «Non è questo» stacca l'offerta dal gruppo
(`stacca_offerta`): resta visibile sotto «tutte» come non mappata. Sola lettura per il resto.

Selettori per i test: `offerte-tutte` (interruttore), `offerte-<catena>`, `offerta-<id>`,
`gruppo-offerta-<id>`, `non-e-questo-<id>`, `offerte-vuote`, `offerte-non-disponibili`.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import OffertaLetta, offerte_valide, stacca_offerta
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.orologio import Orologio
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.volantini.testi import (
    euro,
    nome_catena,
    offerte_per_catena,
    testo_con_marca,
    testo_condizione,
    testo_confidenza,
    testo_prezzo_unitario,
    testo_validita,
)

log = logging.getLogger(__name__)

PERCORSO_OFFERTE = "/offerte"
TESTO_VUOTE = "Nessuna offerta valida oggi."
TESTO_VUOTE_MAPPATE = "Nessuna offerta valida oggi abbinata ai tuoi gruppi."
TESTO_NON_DISPONIBILI = "Offerte non disponibili: riprova tra poco."


def mostra_offerta(offerta: OffertaLetta, *, stacca: Callable[[], Awaitable[None]]) -> None:
    with ui.card().mark(f"offerta-{offerta.id}"):
        ui.label(testo_con_marca(offerta.testo_grezzo, offerta.marca)).classes("text-bold")
        with ui.row().classes("items-center"):
            if offerta.prezzo_confezione is not None:
                ui.label(euro(offerta.prezzo_confezione))
            ui.label(testo_prezzo_unitario(offerta.prezzo_unitario, offerta.unita))
            ui.label(
                testo_condizione(offerta.condizione, offerta.quantita_minima, offerta.limite_pezzi)
            )
        if offerta.validita_da and offerta.validita_a:
            ui.label(testo_validita(offerta.validita_da, offerta.validita_a)).classes(
                "text-caption"
            )
        with ui.row().classes("items-center"):
            gruppo = offerta.nome_gruppo or "Non mappata"
            ui.label(f"Gruppo: {gruppo}").mark(f"gruppo-offerta-{offerta.id}")
            if offerta.group_id is not None:
                ui.label(f"confidenza {testo_confidenza(offerta.confidenza)}").classes(
                    "text-caption"
                )
                ui.button("Non è questo", on_click=stacca).props("flat dense").mark(
                    f"non-e-questo-{offerta.id}"
                )


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_OFFERTE)
    async def pagina_offerte() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        ui.label("Offerte valide oggi").classes("text-2xl")
        ui.link("Home", "/").mark("link-home")
        stato = {"tutte": False}
        interruttore = ui.switch("Tutte, anche quelle non abbinate").mark("offerte-tutte")
        area = ui.column().classes("w-full")

        async def disegna() -> None:
            oggi = oggi_in_italia(orologio())
            try:
                offerte = await offerte_valide(session_factory, user_id=user_id, oggi=oggi)
            except (SQLAlchemyError, OSError) as errore:
                log.warning("Offerte non lette: %s", type(errore).__name__)
                area.clear()
                with area:
                    ui.label(TESTO_NON_DISPONIBILI).mark("offerte-non-disponibili")
                return
            area.clear()
            with area:
                divise = offerte_per_catena(offerte, tutte=stato["tutte"])
                if not divise:
                    testo = TESTO_VUOTE if stato["tutte"] else TESTO_VUOTE_MAPPATE
                    ui.label(testo).mark("offerte-vuote")
                for catena, della_catena in divise:
                    with ui.column().mark(f"offerte-{catena}"):
                        ui.label(nome_catena(catena)).classes("text-xl")
                        for offerta in della_catena:
                            mostra_offerta(offerta, stacca=_stacca(offerta.id))

        def _stacca(offer_id: uuid.UUID) -> Callable[[], Awaitable[None]]:
            async def stacca() -> None:
                if await stacca_offerta(session_factory, user_id=user_id, offer_id=offer_id):
                    ui.notify("Offerta staccata dal gruppo")
                await disegna()

            return stacca

        async def cambia() -> None:
            stato["tutte"] = bool(interruttore.value)
            await disegna()

        interruttore.on_value_change(cambia)
        await disegna()
        return None
