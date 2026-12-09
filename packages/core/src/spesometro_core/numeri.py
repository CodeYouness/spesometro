"""Numeri letti da un JSON salvato (il `risultato` dei `Job`): funzione pura, nessuna dipendenza."""

from decimal import Decimal, InvalidOperation
from typing import Any


def decimale_dal_json(valore: Any) -> Decimal | None:
    """Il numero come `Decimal`, o `None` se manca, è un booleano, non è un numero o non è
    finito (`NaN`, infinito): un `risultato` vecchio o rovinato non rompe la pagina."""
    if valore is None or isinstance(valore, bool):
        return None
    try:
        numero = Decimal(str(valore))
    except InvalidOperation:
        return None
    return numero if numero.is_finite() else None
