"""Intervalli di confidenza al 95% per le metriche dell'eval (rifiniture 13, ADR 0035).

- **Wilson** per le proporzioni con successi e prove contati (precision e recall delle offerte,
  accuratezze): regge anche a 0 o a n successi su n, dove l'intervallo normale si schiaccia.
- **Bootstrap percentile** sulle unità indipendenti (lo scontrino, non la riga: le righe dello
  stesso scontrino non sono indipendenti): si ricampionano le unità con reinserimento e si
  ricalcola la metrica; seme fisso, quindi lo stesso intervallo a ogni corsa.

Funzioni pure, senza dipendenze oltre la libreria standard.
"""

import math
import random
from collections.abc import Callable, Sequence

Z_95 = 1.959963984540054
RIPETIZIONI = 2000


def wilson(successi: int, prove: int, z: float = Z_95) -> tuple[float, float] | None:
    """Intervallo di Wilson della proporzione `successi / prove`; `None` senza prove."""
    if prove <= 0:
        return None
    p = successi / prove
    z2 = z * z
    centro = (p + z2 / (2 * prove)) / (1 + z2 / prove)
    margine = z * math.sqrt(p * (1 - p) / prove + z2 / (4 * prove * prove)) / (1 + z2 / prove)
    # Agli estremi il limite è esatto: 0 successi → 0, tutti → 1 (niente residui di virgola).
    basso = 0.0 if successi == 0 else max(0.0, centro - margine)
    alto = 1.0 if successi == prove else min(1.0, centro + margine)
    return basso, alto


def bootstrap[T](
    unita: Sequence[T],
    metrica: Callable[[list[T]], float | None],
    *,
    ripetizioni: int = RIPETIZIONI,
    seme: int = 0,
    livello: float = 0.95,
) -> tuple[float, float] | None:
    """Percentili `(1 - livello) / 2` e `(1 + livello) / 2` della metrica sui ricampionamenti
    delle unità; i campioni su cui la metrica non è definita (`None`) si saltano. `None` senza
    unità o senza alcun valore."""
    if not unita:
        return None
    generatore = random.Random(seme)
    valori = sorted(
        v
        for v in (
            metrica(generatore.choices(list(unita), k=len(unita))) for _ in range(ripetizioni)
        )
        if v is not None
    )
    if not valori:
        return None
    coda = (1 - livello) / 2
    return _percentile(valori, coda), _percentile(valori, 1 - coda)


def _percentile(ordinati: Sequence[float], quota: float) -> float:
    """Percentile con interpolazione lineare (come `numpy.percentile` di default)."""
    posizione = quota * (len(ordinati) - 1)
    sotto = math.floor(posizione)
    sopra = min(sotto + 1, len(ordinati) - 1)
    return ordinati[sotto] + (ordinati[sopra] - ordinati[sotto]) * (posizione - sotto)
