"""«Annulla» in riga per 10 secondi dopo «È finito» e «Non è questo» (rifiniture 09b, ADR 0029
precisazione 9/12). `ui.notification` non ha azioni: la riga sta in un contenitore della pagina,
con un link blu e un timer che la toglie."""

from collections.abc import Awaitable, Callable

from nicegui import ui

from spesometro_web.stile.componenti import link_azione

DURATA_ANNULLA_S = 10.0
TESTO_ANNULLA = "Annulla"


def offri_annulla(
    area: ui.element, testo: str, annulla: Callable[[], Awaitable[None]], *, marker: str
) -> None:
    """Nel contenitore `area` (svuotato) la riga «testo · Annulla» per `DURATA_ANNULLA_S`."""
    area.clear()

    async def clic() -> None:
        area.clear()  # un clic solo: il link sparisce prima di annullare
        # Il link è appena stato cancellato: ciò che `annulla` disegna o notifica (l'errore)
        # va nel contenitore, che resta, non nello slot del link (code review, 9/12).
        with area:
            await annulla()

    with area, ui.row().classes("items-center gap-2 sc-annulla").mark("riga-annulla"):
        ui.label(testo).classes("sc-mono")
        link_azione(TESTO_ANNULLA, clic).mark(marker)
        ui.timer(DURATA_ANNULLA_S, area.clear, once=True)
