"""Badge «non rivisto»: il segno di ogni dato deciso dal matching e non ancora rivisto.

La coda di revisione non blocca (ADR 0021): i dati `auto` si usano subito e, dove compaiono, si
riconoscono da questo badge. Lo usano la pagina di revisione e le pagine `/magazzino` e `/lista`.
Selettore per i test: `non-rivisto`.
"""

from nicegui import ui
from spesometro_core import StatoProvenienza

from spesometro_web.stile.componenti import macchina

TESTO_NON_RIVISTO = "non rivisto"
MARKER_NON_RIVISTO = "non-rivisto"


def non_rivisto(stato: str) -> bool:
    """Il dato con questo `stato` di provenienza porta il badge? Solo se `auto`."""
    return stato == StatoProvenienza.AUTO.value


def badge_non_rivisto(stato: str = StatoProvenienza.AUTO.value) -> ui.label | None:
    """Il badge, nel contenitore corrente, se il dato è `auto`; altrimenti nulla. Tratteggiato:
    è un dato della macchina (DESIGN.md)."""
    if not non_rivisto(stato):
        return None
    return macchina(TESTO_NON_RIVISTO).mark(MARKER_NON_RIVISTO)
