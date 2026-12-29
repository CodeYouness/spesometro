"""`/collega`, il consenso a un assistente, e `/collegamenti`, l'elenco (ADR 0038).

Tutte e due dietro il login: l'utente viene dalla sessione, mai dall'URL. Il consenso è un
bottone di questa pagina (websocket di NiceGUI), non un indirizzo che si possa far aprire.

Selettori: `consenso`, `consenso-chi`, `consenso-destinazione`, `consenso-locale`, `autorizza`,
`rifiuta`, `consenso-messaggio`; `mcp-indirizzo`, `copia-indirizzo`, `collegamento`, `scollega`,
`nessun-collegamento`, `collegamenti-messaggio`.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable

from nicegui import app, ui
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.connettore import collegamenti_dell_utente, scollega
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.connettore import testi
from spesometro_web.connettore.indirizzi import (
    PERCORSO_COLLEGAMENTI,
    PERCORSO_CONSENSO,
    ritorno_locale,
)
from spesometro_web.connettore.server import Connettore
from spesometro_web.cornice import cornice
from spesometro_web.demo import e_account_demo
from spesometro_web.sessione import CHIAVE_EMAIL, utente_corrente_id
from spesometro_web.stile.componenti import bottone_primario, link_azione
from spesometro_web.stile.componenti import titolo as titolo_pagina

log = logging.getLogger(__name__)

_ERRORI_DEL_DATABASE = (SQLAlchemyError, OSError)


def registra_pagine(*, session_factory: FabbricaSessioni, connettore: Connettore | None) -> None:
    @ui.page(PERCORSO_CONSENSO)
    def pagina_consenso(richiesta: str = "") -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        titolo_pagina(testi.TITOLO_CONSENSO)
        aperta = None if connettore is None else connettore.accesso.richiesta(richiesta)
        if connettore is None or aperta is None or e_account_demo(user_id):
            if connettore is None:
                motivo = testi.NON_ATTIVO
            else:
                motivo = testi.DEMO_ESCLUSA if aperta is not None else testi.RICHIESTA_SCADUTA
            ui.label(motivo).mark("consenso-messaggio")
            return None

        def torna(indirizzo: str | None) -> None:
            if indirizzo is None:
                ui.notify(testi.RICHIESTA_SCADUTA, type="warning")
                return
            ui.navigate.to(indirizzo)

        with ui.column().classes("sc-carta sc-prosa gap-3 q-pa-md").mark("consenso"):
            email = str(app.storage.user.get(CHIAVE_EMAIL, ""))
            ui.label(testi.testo_chi(email, aperta.nome_client)).mark("consenso-chi")
            ui.label("Potrà:")
            for voce in testi.PUO_FARE:
                ui.label(f"• {voce}")
            ui.label(testi.NON_PUO_FARE)
            ui.label(testi.AVVISO_DATI)
            ui.label(testi.testo_destinazione(aperta.ritorno)).mark("consenso-destinazione")
            if ritorno_locale(aperta.ritorno):
                ui.label(testi.AVVISO_LOCALE).classes("text-bold").mark("consenso-locale")
            ui.label(testi.AVVISO_TUO).classes("text-bold")
            with ui.row().classes("gap-3 items-center"):
                bottone_primario(
                    "Autorizza",
                    lambda: torna(connettore.accesso.approva(richiesta, user_id=user_id)),
                ).mark("autorizza")
                link_azione("Rifiuta", lambda: torna(connettore.accesso.rifiuta(richiesta))).mark(
                    "rifiuta"
                )
        return None

    @ui.page(PERCORSO_COLLEGAMENTI)
    async def pagina_collegamenti() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        titolo_pagina(testi.TITOLO_COLLEGAMENTI)
        if connettore is None or e_account_demo(user_id):
            ui.label(testi.NON_ATTIVO if connettore is None else testi.DEMO_ESCLUSA).mark(
                "collegamenti-messaggio"
            )
            return None
        risorsa = connettore.indirizzo.risorsa
        with ui.column().classes("sc-prosa gap-3"):
            ui.label(testi.INTRO_COLLEGAMENTI)
            with ui.row().classes("items-center gap-3"):
                ui.label(risorsa).classes("sc-mono").mark("mcp-indirizzo")
                link_azione("Copia", lambda: ui.clipboard.write(risorsa)).mark("copia-indirizzo")
            for numero, passo in enumerate(testi.PASSI, start=1):
                ui.label(f"{numero}. {passo}")
            ui.label(testi.AVVISO_DATI)
            ui.label(testi.AVVISO_DURATA)
            ui.label(testi.AVVISO_PREZZI)

        @ui.refreshable
        async def elenco() -> None:
            try:
                collegamenti = await collegamenti_dell_utente(session_factory, user_id=user_id)
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Collegamenti non letti: %s", type(errore).__name__)
                ui.label(testi.NON_DISPONIBILE).mark("collegamenti-messaggio")
                return
            if not collegamenti:
                ui.label(testi.NESSUN_COLLEGAMENTO).mark("nessun-collegamento")
            for c in collegamenti:
                with ui.row().classes("items-center gap-3 w-full").mark("collegamento"):
                    ui.label(c.nome_client)
                    ui.label(testi.testo_uso(c.creato_il, c.ultimo_uso_il, c.chiamate)).classes(
                        "sc-mono"
                    )
                    link_azione("Scollega", togli(c.id)).mark("scollega")

        def togli(collegamento_id: uuid.UUID) -> Callable[[], Awaitable[None]]:
            async def clic() -> None:
                try:
                    await scollega(
                        session_factory, user_id=user_id, collegamento_id=collegamento_id
                    )
                except _ERRORI_DEL_DATABASE as errore:
                    log.warning("Collegamento non tolto: %s", type(errore).__name__)
                    ui.notify(testi.NON_DISPONIBILE, type="negative")
                    return
                await elenco.refresh()

            return clic

        await elenco()
        return None
