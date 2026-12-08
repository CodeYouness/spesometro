"""Forma del verdetto (DESIGN.md, «Verdetto»): parola + segno + variante, il colore per ultimo.

Funzioni pure, testate senza NiceGUI. Le etichette e le regole restano quelle di
`spesometro_core.verdetto` (ADR 0024): qui solo come si mostrano.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from spesometro_core.verdetto import Etichetta, Verdetto


def percentuale(scarto: Decimal) -> str:
    """«−18%», «+7%», «0%»: arrotondata all'intero, segno meno tipografico."""
    intero = int((scarto * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if intero < 0:
        return f"−{-intero}%"
    return f"+{intero}%" if intero > 0 else "0%"


class Segno(StrEnum):
    GIU = "giu"  # il prezzo scende rispetto a quanto paghi: conviene
    PARI = "pari"
    SU = "su"
    FORSE = "forse"  # manca il dato per giudicare
    NESSUNO = "nessuno"


class Variante(StrEnum):
    """Il contenitore: classe CSS `sc-verdetto-<variante>`."""

    CONVIENE = "conviene"
    NORMA = "norma"
    NON_CONVIENE = "non-conviene"
    STORICO = "storico"


@dataclass(frozen=True)
class FormaVerdetto:
    parola: str
    segno: Segno
    variante: Variante
    scarto: str | None  # «−33%», solo dove c'è uno scarto da mostrare


PAROLE = {
    Etichetta.CONVIENE: ("Conviene", Segno.GIU, Variante.CONVIENE),
    Etichetta.NELLA_NORMA: ("Nella norma", Segno.PARI, Variante.NORMA),
    Etichetta.NON_CONVIENE: ("Non conviene", Segno.SU, Variante.NON_CONVIENE),
    Etichetta.STORICO_INSUFFICIENTE: ("Storico insufficiente", Segno.FORSE, Variante.STORICO),
    Etichetta.NON_CONFRONTABILE: ("Non confrontabile", Segno.FORSE, Variante.STORICO),
    Etichetta.ANOMALO: ("Prezzo anomalo", Segno.FORSE, Variante.NON_CONVIENE),
    Etichetta.SOLO_SCONTO: ("Solo sconto dichiarato", Segno.NESSUNO, Variante.STORICO),
    Etichetta.SERVE_CARTA: ("Serve la carta", Segno.NESSUNO, Variante.STORICO),
}
CON_SCARTO = {Etichetta.CONVIENE, Etichetta.NELLA_NORMA, Etichetta.NON_CONVIENE}


def forma_verdetto(verdetto: Verdetto) -> FormaVerdetto:
    """La forma di un verdetto: «Conviene −33%» con il segno giù e il fondo giallo, ecc."""
    parola, segno, variante = PAROLE[verdetto.etichetta]
    scarto = (
        percentuale(verdetto.scarto)
        if verdetto.etichetta in CON_SCARTO and verdetto.scarto is not None
        else None
    )
    return FormaVerdetto(parola=parola, segno=segno, variante=variante, scarto=scarto)


def tacche(confidenza: str) -> int:
    """Le tacche piene della confidenza: alta 3, media 2, bassa 1 (DESIGN.md, «Confidenza»)."""
    return {"alta": 3, "media": 2, "bassa": 1}.get(confidenza, 1)


def risparmio(scarto: Decimal | None) -> Decimal:
    """Per ordinare le «conviene»: il risparmio in positivo (0 senza scarto)."""
    return -scarto if scarto is not None and scarto < 0 else Decimal(0)
