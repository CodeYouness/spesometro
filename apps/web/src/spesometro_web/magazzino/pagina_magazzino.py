"""Pagina `/magazzino`: per ogni gruppo comprato, cosa c'è in casa e quanto è affidabile la stima.

Utente dalla sessione e mai dall'URL. All'apertura il ricalcolo del magazzino
(`ricalcola_magazzino_dopo`, idempotente), poi le voci da `voci_magazzino`; stato e
residuo da `scorta` con oggi = `oggi_in_italia(orologio())`. Una riga per gruppo: nome, stato,
residuo con «≈» (solo al livello 1, «in casa»), «stima provvisoria» sotto i 3 acquisti
(`stima_provvisoria`, decisione 2 del 3/12), data dell'ultimo acquisto e badge «non rivisto».
Ordine e testi in `testi.py`. Col database giù un messaggio, non un errore.

Selettori per i test: `magazzino` (contenitore, figli in ordine), `magazzino-vuoto`,
`magazzino-non-disponibile`, `gruppo-<id>` e `stato-<id>` (id del gruppo), `stima-provvisoria`,
`non-rivisto` (badge), `link-home`.
"""

import logging
import uuid

from nicegui import ui
from spesometro_core.magazzino import Scorta, StatoScorta, stima_provvisoria
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.magazzino import VoceMagazzino, voci_magazzino
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.magazzino import testi
from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.sessione import utente_corrente_id

log = logging.getLogger(__name__)

PERCORSO_MAGAZZINO = "/magazzino"


async def leggi_voci(
    session_factory: FabbricaSessioni, user_id: uuid.UUID
) -> list[VoceMagazzino] | None:
    """Le voci del magazzino dell'utente; `None` col database giù (nel log solo il tipo)."""
    try:
        async with session_factory() as session:
            return await voci_magazzino(session, user_id=user_id)
    except (SQLAlchemyError, OSError) as errore:  # non `Exception`: `CancelledError` passa
        # Solo il tipo: il messaggio potrebbe portare righe degli scontrini.
        log.warning("Magazzino non letto: %s", type(errore).__name__)
        return None


def badge_stima_provvisoria(voce: VoceMagazzino) -> None:
    """Il badge «stima provvisoria», nel contenitore corrente, sotto i 3 acquisti del gruppo."""
    if stima_provvisoria(voce.numero_acquisti):
        ui.badge(testi.TESTO_STIMA_PROVVISORIA, color="grey").props("outline").mark(
            "stima-provvisoria"
        )


def _mostra_voce(voce: VoceMagazzino, adesso: Scorta) -> None:
    with ui.card().mark(f"gruppo-{voce.group_id}"):
        with ui.row().classes("items-center"):
            ui.label(voce.nome_gruppo).classes("text-bold")
            ui.label(testi.testo_stato(adesso.stato)).mark(f"stato-{voce.group_id}")
            if adesso.stato is StatoScorta.IN_CASA and adesso.residuo is not None:
                ui.label(testi.testo_quantita(adesso.residuo, voce.unita_base))
            badge_stima_provvisoria(voce)
            if voce.non_rivisto:
                badge_non_rivisto()
        ui.label(testi.testo_ultimo_acquisto(voce.stima.data_ultimo_acquisto)).classes(
            "text-caption"
        )


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_MAGAZZINO)
    async def pagina_magazzino() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        ui.label("Magazzino").classes("text-2xl")
        ui.link("Home", "/").mark("link-home")
        # Prima di leggere, il ricalcolo (idempotente): rimedia a un ricalcolo fallito dopo il
        # matching e alle righe abbinate prima del magazzino. Se fallisce, si legge quello che c'è.
        await ricalcola_magazzino_dopo(session_factory, user_id)
        voci = await leggi_voci(session_factory, user_id)
        if voci is None:
            ui.label(testi.TESTO_MAGAZZINO_NON_DISPONIBILE).mark("magazzino-non-disponibile")
        elif voci:
            with ui.column().mark("magazzino"):
                for voce, adesso in testi.voci_in_ordine(voci, oggi=oggi_in_italia(orologio())):
                    _mostra_voce(voce, adesso)
        else:
            ui.label(testi.TESTO_MAGAZZINO_VUOTO).mark("magazzino-vuoto")
        return None
