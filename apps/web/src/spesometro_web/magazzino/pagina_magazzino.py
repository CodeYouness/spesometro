"""Pagina `/magazzino`: per ogni gruppo comprato, cosa c'è in casa e quanto è affidabile la stima.

Utente dalla sessione e mai dall'URL. All'apertura il ricalcolo del magazzino
(`ricalcola_magazzino_dopo`, idempotente), poi le voci da `voci_magazzino`; stato e
residuo da `scorta` con oggi = `oggi_in_italia(orologio())`. Una riga per gruppo: nome, stato,
residuo con «≈» (solo al livello 1, «in casa»), «stima provvisoria» al livello 0 o sotto i 3
acquisti (`stima_provvisoria`, decisione 2 del 3/12), data dell'ultimo acquisto e badge «non
rivisto». Ordine e testi in `testi.py`. Col database giù o con un errore sui dati un
messaggio, non un errore.

Selettori per i test: `magazzino` (contenitore, figli in ordine), `magazzino-vuoto`,
`magazzino-non-disponibile`, `gruppo-<id>` e `stato-<id>` (id del gruppo), `stima-provvisoria`,
`non-rivisto` (badge), `link-home`.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import date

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


# Database giù (`SQLAlchemyError`, `OSError`) o dati che il calcolo non regge: un `Decimal` non
# valido, una data fuori scala (`ArithmeticError`, anche `OverflowError`), un valore fuori dagli
# enum (`ValueError`). Non `Exception`: `CancelledError` e gli errori di programma salgono.
_ERRORI_DELLA_PAGINA = (SQLAlchemyError, OSError, ArithmeticError, ValueError)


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
        oggi = oggi_in_italia(orologio())
        righe = await calcola_dalle_voci(
            session_factory, user_id, lambda voci: testi.voci_in_ordine(voci, oggi=oggi), oggi=oggi
        )
        if righe is None:
            ui.label(testi.TESTO_MAGAZZINO_NON_DISPONIBILE).mark("magazzino-non-disponibile")
        elif righe:
            with ui.column().mark("magazzino"):
                for voce, adesso in righe:
                    _mostra_voce(voce, adesso)
        else:
            ui.label(testi.TESTO_MAGAZZINO_VUOTO).mark("magazzino-vuoto")
        return None
