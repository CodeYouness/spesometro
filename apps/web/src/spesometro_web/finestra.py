"""Finestra scorrevole in memoria (un solo processo, ADR 0009): il connettore e la chat."""

from collections import deque
from collections.abc import Hashable
from datetime import datetime, timedelta

MASSIMO_CHIAVI = 10_000


class FinestraScorrevole[K: Hashable]:
    """Al più `massimo` eventi per chiave in `durata`; oltre `massimo_chiavi` esce la chiave che
    non si vede da più tempo."""

    def __init__(
        self, massimo: int, durata: timedelta, *, massimo_chiavi: int = MASSIMO_CHIAVI
    ) -> None:
        self._massimo = massimo
        self._durata = durata
        self._massimo_chiavi = massimo_chiavi
        self._eventi: dict[K, deque[datetime]] = {}

    def piena(self, chiave: K, adesso: datetime) -> bool:
        """La chiave è al massimo? Non conta nulla."""
        soglia = adesso - self._durata
        return sum(e > soglia for e in self._eventi.get(chiave, ())) >= self._massimo

    def ammetti(self, chiave: K, adesso: datetime) -> bool:
        """Conta l'evento e dice se ci sta; uno rifiutato non si conta."""
        soglia = adesso - self._durata
        for altra in [k for k, v in self._eventi.items() if v[-1] <= soglia]:
            del self._eventi[altra]
        if self.piena(chiave, adesso):
            return False
        eventi = self._eventi.pop(chiave, deque())
        while eventi and eventi[0] <= soglia:
            eventi.popleft()
        while len(self._eventi) >= self._massimo_chiavi:
            del self._eventi[next(iter(self._eventi))]
        eventi.append(adesso)
        self._eventi[chiave] = eventi  # in fondo: è la più recente
        return True
