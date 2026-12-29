"""Finestra scorrevole in memoria (un solo processo, ADR 0009): il connettore e la chat."""

from collections import deque
from collections.abc import Hashable
from datetime import datetime, timedelta


class FinestraScorrevole[K: Hashable]:
    """Al più `massimo` eventi per chiave in `durata`."""

    def __init__(self, massimo: int, durata: timedelta) -> None:
        self._massimo = massimo
        self._durata = durata
        self._eventi: dict[K, deque[datetime]] = {}

    def ammetti(self, chiave: K, adesso: datetime) -> bool:
        """Conta l'evento e dice se ci sta; uno rifiutato non si conta."""
        soglia = adesso - self._durata
        for altra in [k for k, v in self._eventi.items() if v[-1] <= soglia]:
            del self._eventi[altra]
        eventi = self._eventi.setdefault(chiave, deque())
        while eventi and eventi[0] <= soglia:
            eventi.popleft()
        if len(eventi) >= self._massimo:
            return False
        eventi.append(adesso)
        return True
