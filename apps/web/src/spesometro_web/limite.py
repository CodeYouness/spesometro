"""Limite dei tentativi di accesso: finestre mobili in memoria del processo.

Due conteggi (rifiniture 03, 9/12): per coppia indirizzo + email normalizzata (5 errori in
15 minuti bloccano solo quella coppia: in aula un solo NAT non blocca tutti) e per solo
indirizzo, con un tetto largo (30 in 15 minuti) contro il brute force su molte email.
Un accesso riuscito azzera solo la coppia.

Un solo processo e un solo worker (SPEC §7): lo stato vive qui, in un'istanza creata
una volta in `main.py` e iniettata; ogni test ne crea una nuova.
"""

from collections import defaultdict, deque
from collections.abc import Hashable
from datetime import datetime, timedelta

MAX_FALLITI = 5
MAX_PER_INDIRIZZO = 30
FINESTRA = timedelta(minutes=15)


def normalizza_email(email: str) -> str:
    return email.strip().casefold()


class _Finestre[K: Hashable]:
    def __init__(self, massimo: int) -> None:
        self._massimo = massimo
        self._falliti: defaultdict[K, deque[datetime]] = defaultdict(deque)

    def _purga(self, chiave: K, adesso: datetime) -> int:
        istanti = self._falliti.get(chiave)
        if istanti is None:
            return 0
        while istanti and adesso - istanti[0] >= FINESTRA:
            istanti.popleft()
        if not istanti:
            del self._falliti[chiave]
        return len(istanti)

    def piena(self, chiave: K, adesso: datetime) -> bool:
        return self._purga(chiave, adesso) >= self._massimo

    def registra(self, chiave: K, adesso: datetime) -> None:
        for vecchia in list(self._falliti):  # niente chiavi mai più tornate in memoria
            self._purga(vecchia, adesso)
        self._falliti[chiave].append(adesso)

    def togli(self, chiave: K) -> None:
        self._falliti.pop(chiave, None)

    def chiavi(self) -> set[K]:
        return set(self._falliti)


class LimiteTentativi:
    def __init__(self) -> None:
        self._coppie: _Finestre[tuple[str, str]] = _Finestre(MAX_FALLITI)
        self._indirizzi: _Finestre[str] = _Finestre(MAX_PER_INDIRIZZO)

    def bloccato(self, indirizzo: str, email: str, adesso: datetime) -> bool:
        coppia = (indirizzo, normalizza_email(email))
        return self._indirizzi.piena(indirizzo, adesso) or self._coppie.piena(coppia, adesso)

    def registra_fallito(self, indirizzo: str, email: str, adesso: datetime) -> None:
        self._coppie.registra((indirizzo, normalizza_email(email)), adesso)
        self._indirizzi.registra(indirizzo, adesso)

    def azzera(self, indirizzo: str, email: str) -> None:
        self._coppie.togli((indirizzo, normalizza_email(email)))

    def indirizzi_tracciati(self) -> set[str]:
        return self._indirizzi.chiavi()

    def coppie_tracciate(self) -> set[tuple[str, str]]:
        return self._coppie.chiavi()
