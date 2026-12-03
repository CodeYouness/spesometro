"""Pagina `/lista`: cosa sta per finire nei prossimi 7 giorni, con la quantità per due settimane.

Calcolata a ogni apertura dalle voci del magazzino (`leggi_voci`, la stessa lettura di
`/magazzino`, dopo lo stesso ricalcolo), senza tabella (ADR 0022 punto 7); utente dalla
sessione, mai dall'URL. Entrano le voci per cui `da_comprare` non è `None`, con oggi =
`oggi_in_italia(orologio())`. Divisa per catena dell'ultimo acquisto (Lidl, Eurospin, Coop,
«Altro negozio»), con in cima il criterio: senza offerte non è un confronto di prezzi (ADR 0022
punto 5). Ogni voce: nome del gruppo, quantità con «≈», promemoria dell'ultimo acquisto,
«stima provvisoria» sotto i 3 acquisti e badge «non rivisto». Testi e sezioni in `testi.py`.
Col database giù un messaggio, non un errore.

Selettori per i test: `lista` (contenitore), `lista-vuota`, `lista-non-disponibile`,
`criterio`, `catena-<catena>` (valore di `Catena`), `voce-<group_id>`, `stima-provvisoria`,
`non-rivisto` (badge), `link-home`.
"""

from decimal import Decimal

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.magazzino import VoceMagazzino
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.magazzino import testi
from spesometro_web.magazzino.pagina_magazzino import badge_stima_provvisoria, leggi_voci
from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.sessione import utente_corrente_id

PERCORSO_LISTA = "/lista"


def _mostra_voce(voce: VoceMagazzino, quantita: Decimal) -> None:
    with ui.card().mark(f"voce-{voce.group_id}"):
        with ui.row().classes("items-center"):
            ui.label(voce.nome_gruppo).classes("text-bold")
            ui.label(testi.testo_quantita(quantita, voce.unita_base))
            badge_stima_provvisoria(voce)
            if voce.non_rivisto:
                badge_non_rivisto()
        ui.label(testi.testo_promemoria(voce.ultimo_acquisto)).classes("text-caption")


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_LISTA)
    async def pagina_lista() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        ui.label("Lista").classes("text-2xl")
        ui.label(testi.TESTO_CRITERIO).mark("criterio")
        ui.link("Home", "/").mark("link-home")
        # Prima di leggere, il ricalcolo (idempotente): rimedia a un ricalcolo fallito dopo il
        # matching e alle righe abbinate prima del magazzino. Se fallisce, si legge quello che c'è.
        await ricalcola_magazzino_dopo(session_factory, user_id)
        voci = await leggi_voci(session_factory, user_id)
        if voci is None:
            ui.label(testi.TESTO_LISTA_NON_DISPONIBILE).mark("lista-non-disponibile")
            return None
        sezioni = testi.sezioni_lista(voci, oggi=oggi_in_italia(orologio()))
        if not sezioni:
            ui.label(testi.TESTO_LISTA_VUOTA).mark("lista-vuota")
            return None
        with ui.column().mark("lista"):
            for catena, voci_della_sezione in sezioni:
                with ui.column().mark(f"catena-{catena.value}"):
                    ui.label(testi.nome_sezione(catena)).classes("text-lg")
                    for voce, quantita in voci_della_sezione:
                        _mostra_voce(voce, quantita)
        return None
