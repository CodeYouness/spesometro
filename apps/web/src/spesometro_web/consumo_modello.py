"""Riga «modello · tempo · costo» sotto scontrino, volantino e risposta della chat
(rifiniture 05, 9/12): l'AI che lavora si vede, con i dati già salvati nel `risultato` del `Job`
(`modello`, `durata_s`, `costo_usd`) o nel messaggio della chat (modello e costo).

Senza modello nessuna riga; le parti mancanti (per esempio la durata dei `Job` di prima del
9/12) si omettono. Stile della macchina (DESIGN.md): mono, grigio, 11 px.
"""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from nicegui import ui

MILLESIMO = Decimal("0.001")


def _decimale(valore: Any) -> Decimal | None:
    if valore is None or isinstance(valore, bool):
        return None
    try:
        numero = Decimal(str(valore))
    except InvalidOperation:
        return None
    return numero if numero.is_finite() else None


def testo_durata(secondi: float) -> str:
    if secondi < 60:
        return f"{secondi:.1f} s".replace(".", ",")
    minuti, resto = divmod(round(secondi), 60)
    return f"{minuti} min {resto} s"


def testo_costo(costo_usd: Decimal) -> str:
    """Tre decimali sotto il dollaro (un lavoro costa millesimi), due sopra."""
    if 0 < costo_usd < MILLESIMO / 2:
        return "meno di 0,001 USD"
    if costo_usd < 1:
        return f"{costo_usd.quantize(MILLESIMO):.3f} USD".replace(".", ",")
    return f"{costo_usd.quantize(Decimal('0.01')):.2f} USD".replace(".", ",")


def testo_consumo(
    modello: str | None, durata_s: float | None, costo_usd: Decimal | None
) -> str | None:
    if not modello:
        return None
    parti = [modello]
    if durata_s is not None:
        parti.append(testo_durata(durata_s))
    if costo_usd is not None:
        parti.append(testo_costo(costo_usd))
    return " · ".join(parti)


def consumo_da_risultato(
    risultato: Mapping[str, Any] | None,
) -> tuple[str | None, float | None, Decimal | None]:
    """Modello, durata e costo dal `risultato` di un `Job`; ciò che manca o non è un numero
    vale `None`."""
    r = risultato or {}
    modello = r.get("modello")
    durata = _decimale(r.get("durata_s"))
    return (
        modello if isinstance(modello, str) else None,
        None if durata is None else float(durata),
        _decimale(r.get("costo_usd")),
    )


def riga_consumo(
    modello: str | None, durata_s: float | None, costo_usd: Decimal | None, *, marker: str
) -> ui.label | None:
    """La riga, se c'è il modello; altrimenti nulla."""
    testo = testo_consumo(modello, durata_s, costo_usd)
    if testo is None:
        return None
    return ui.label(testo).classes("sc-consumo").mark(marker)
