"""Fascia dell'account demo: «storico sintetico» su ogni pagina autenticata (SPEC §8, ADR 0028).

Dal 18/12 nessuna pagina chiama più `fascia_demo` (ADR 0028, seconda precisazione): resta in uso
`e_account_demo`. Il resto di questa nota descrive la fascia com'era.

L'account demo arriva da `DEMO_USER_ID` (`Impostazioni.demo_user_id`) e `mount_ui` lo imposta
una volta all'avvio. Ogni pagina autenticata chiama `fascia_demo` in cima, tramite `cornice`:
la fascia compare solo se l'utente della sessione è la demo, mai sul login.

Rifiniture 02 (9/12): accanto al testo, «n/30 lavori oggi» (la quota demo, ADR 0030). La fascia
si disegna subito; il conteggio arriva dopo, letto in modo asincrono: col database giù la fascia
resta senza conteggio.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from nicegui import background_tasks, ui
from spesometro_core.guardrail import QUOTA_DEMO_JOB
from sqlalchemy.exc import SQLAlchemyError

log = logging.getLogger(__name__)

TESTO_FASCIA = "Storico sintetico · account demo generato da script"

type LetturaLavori = Callable[[uuid.UUID], Awaitable[int]]

_demo_user_id: uuid.UUID | None = None
_lavori_di_oggi: LetturaLavori | None = None


def imposta_account_demo(
    user_id: uuid.UUID | None, lavori_di_oggi: LetturaLavori | None = None
) -> None:
    """Lo chiama `mount_ui`; `None` = nessun account demo (nessuna fascia). `lavori_di_oggi`:
    i lavori della quota consumati oggi; `None`, la fascia non li mostra."""
    global _demo_user_id, _lavori_di_oggi
    _demo_user_id = user_id
    _lavori_di_oggi = lavori_di_oggi


def e_account_demo(user_id: uuid.UUID | None) -> bool:
    return user_id is not None and user_id == _demo_user_id


def testo_lavori(usati: int) -> str:
    return f"{usati}/{QUOTA_DEMO_JOB} lavori oggi"


def fascia_demo(user_id: uuid.UUID) -> None:
    """La fascia in cima alla pagina, solo per l'account demo (`user_id` dalla sessione)."""
    if not e_account_demo(user_id):
        return
    # La striscia «copia non fiscale» dello scontrino (DESIGN.md, «Fascia demo»).
    with ui.element("div").classes("sc-fascia-demo sc-etichetta").mark("fascia-demo"):
        ui.label(TESTO_FASCIA).classes("sc-fascia-demo-testo")
        lavori = ui.label("").classes("sc-fascia-demo-lavori").mark("lavori-demo")
        lavori.set_visibility(False)
    lettura = _lavori_di_oggi
    if lettura is None:
        return

    async def conta() -> None:
        try:
            usati = await lettura(user_id)
        except asyncio.CancelledError:
            raise
        except (SQLAlchemyError, OSError) as errore:
            log.warning("Lavori della demo non letti: %s", type(errore).__name__)
            return
        lavori.set_text(f"· {testo_lavori(usati)}")
        lavori.set_visibility(True)

    # Un task, non un `ui.timer`: il timer partiva mentre la pagina aspettava il database e
    # gli elementi disegnati dopo finivano fuori pagina (visto su /chat, 9/12).
    background_tasks.create(conta(), name="lavori-demo")
