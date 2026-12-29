"""Limite dei tentativi di accesso: finestre mobili in memoria del processo.

Tre conteggi in 15 minuti (rifiniture 03, 9/12; S5-16):
- coppia indirizzo + email normalizzata: 5 errori bloccano solo quella coppia (in aula un solo NAT
  non blocca tutti);
- solo indirizzo, con un tetto largo (30) sui tentativi con molte email;
- sola email, da qualunque indirizzo: dopo 10 errori ogni tentativo aspetta prima di essere
  provato (5 s, 15 s, poi 60 s), mai un rifiuto secco.

Il tentativo si conta prima della verifica (`prenota`) e il posto si restituisce solo se l'accesso
riesce o se il servizio non ha giudicato la password: ogni altra uscita, annullamento compreso, lo
lascia contato. Per email c'è una verifica in corso alla volta; chi aspetta non occupa l'email, ed
è al più `MASSIMO_IN_ATTESA` in tutto: gli altri sanno subito di dover riprovare, e non contano
perché non arrivano alla verifica. Senza un indirizzo riconosciuto (`indirizzo.py`) i conteggi per
coppia e per indirizzo non si applicano.

Un solo processo e un solo worker (SPEC §7): lo stato vive qui, in un'istanza creata
una volta in `main.py` e iniettata; ogni test ne crea una nuova.
"""

from collections import deque
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, auto

MAX_FALLITI = 5
MAX_PER_INDIRIZZO = 30
FINESTRA = timedelta(minutes=15)
ERRORI_PRIMA_DELL_ATTESA = 10
ATTESE_S = (5.0, 15.0, 60.0)
MASSIMO_IN_ATTESA = 20
MASSIMO_CHIAVI = 10_000
INTERVALLO_PULIZIA = timedelta(minutes=1)
LUNGHEZZA_EMAIL = 320  # la più lunga possibile: oltre, la chiave si taglia


def normalizza_email(email: str) -> str:
    return email.strip().casefold()[:LUNGHEZZA_EMAIL]


class _Finestre[K: Hashable]:
    """Gli istanti dei tentativi per chiave. Le chiavi scadute escono a intervalli; oltre il
    massimo esce quella che non si vede da più tempo."""

    def __init__(self, massimo_chiavi: int) -> None:
        self._massimo_chiavi = massimo_chiavi
        self._istanti: dict[K, deque[datetime]] = {}
        self._pulite_il: datetime | None = None

    def quanti(self, chiave: K, adesso: datetime) -> int:
        istanti = self._istanti.get(chiave)
        if istanti is None:
            return 0
        while istanti and adesso - istanti[0] >= FINESTRA:
            istanti.popleft()
        if not istanti:
            del self._istanti[chiave]
        return len(istanti)

    def segna(self, chiave: K, adesso: datetime) -> None:
        if self._pulite_il is None or adesso - self._pulite_il >= INTERVALLO_PULIZIA:
            for vecchia in list(self._istanti):
                self.quanti(vecchia, adesso)
            self._pulite_il = adesso
        istanti = self._istanti.pop(chiave, deque())
        while len(self._istanti) >= self._massimo_chiavi:
            del self._istanti[next(iter(self._istanti))]
        istanti.append(adesso)
        self._istanti[chiave] = istanti  # in fondo: è la più recente

    def restituisci(self, chiave: K, istante: datetime) -> None:
        istanti = self._istanti.get(chiave)
        if istanti is None or istante not in istanti:
            return  # già fuori dalla finestra
        istanti.remove(istante)
        if not istanti:
            del self._istanti[chiave]

    def togli(self, chiave: K) -> None:
        self._istanti.pop(chiave, None)

    def chiavi(self) -> set[K]:
        return set(self._istanti)


class Rifiuto(Enum):
    TROPPI = auto()  # coppia o indirizzo al massimo
    IN_CORSO = auto()  # un altro tentativo per l'email, o troppi in attesa


@dataclass(frozen=True, slots=True)
class Posto:
    """Un tentativo già contato; `attesa_s`: quanto aspettare prima di provarlo."""

    indirizzo: str
    email: str
    istante: datetime
    attesa_s: float


class LimiteTentativi:
    def __init__(self, *, massimo_chiavi: int = MASSIMO_CHIAVI) -> None:
        self._coppie: _Finestre[tuple[str, str]] = _Finestre(massimo_chiavi)
        self._indirizzi: _Finestre[str] = _Finestre(massimo_chiavi)
        self._email: _Finestre[str] = _Finestre(massimo_chiavi)
        self._in_corso: dict[str, Posto] = {}
        self._in_attesa: dict[int, Posto] = {}

    def bloccato(self, indirizzo: str, email: str, adesso: datetime) -> bool:
        if not indirizzo:  # indirizzo non riconosciuto: restano l'attesa per email e i tetti
            return False
        coppia = (indirizzo, normalizza_email(email))
        return (
            self._indirizzi.quanti(indirizzo, adesso) >= MAX_PER_INDIRIZZO
            or self._coppie.quanti(coppia, adesso) >= MAX_FALLITI
        )

    def prenota(self, indirizzo: str, email: str, adesso: datetime) -> Posto | Rifiuto:
        """Conta il tentativo, tutto in un passo senza attese: due insieme non vedono lo stesso
        conteggio. Chi riceve un `Posto` chiama `concludi` alla fine, comunque vada."""
        email = normalizza_email(email)
        if self.bloccato(indirizzo, email, adesso):
            return Rifiuto.TROPPI
        attesa = self._attesa(email, adesso)
        if attesa:
            if len(self._in_attesa) >= MASSIMO_IN_ATTESA:
                return Rifiuto.IN_CORSO
        elif email in self._in_corso:
            return Rifiuto.IN_CORSO
        posto = Posto(indirizzo, email, adesso, attesa)
        if attesa:
            self._in_attesa[id(posto)] = posto
        else:
            self._in_corso[email] = posto
        if indirizzo:
            self._coppie.segna((indirizzo, email), adesso)
            self._indirizzi.segna(indirizzo, adesso)
        self._email.segna(email, adesso)
        return posto

    def inizia(self, posto: Posto) -> bool:
        """Finita l'attesa, il tentativo passa alla verifica. L'email si tiene solo da qui, per
        il tempo della verifica: chi aspetta non la occupa. `False` se un altro la sta provando
        in questo momento, e allora il tentativo non conta."""
        if self._in_attesa.pop(id(posto), None) is None:
            return True  # senza attesa: l'email è già sua da `prenota`
        if posto.email in self._in_corso:
            self.restituisci(posto)
            return False
        self._in_corso[posto.email] = posto
        return True

    def _attesa(self, email: str, adesso: datetime) -> float:
        oltre = self._email.quanti(email, adesso) - ERRORI_PRIMA_DELL_ATTESA
        return 0.0 if oltre < 0 else ATTESE_S[min(oltre, len(ATTESE_S) - 1)]

    def restituisci(self, posto: Posto) -> None:
        """Il servizio non ha giudicato la password: il tentativo non conta."""
        self._coppie.restituisci((posto.indirizzo, posto.email), posto.istante)
        self._indirizzi.restituisci(posto.indirizzo, posto.istante)
        self._email.restituisci(posto.email, posto.istante)

    def riuscito(self, posto: Posto) -> None:
        """Il posto torna, e la coppia e l'email ripartono da zero; l'indirizzo no."""
        self.restituisci(posto)
        self._coppie.togli((posto.indirizzo, posto.email))
        self._email.togli(posto.email)

    def concludi(self, posto: Posto) -> None:
        """L'email può provare di nuovo. Non tocca i conteggi."""
        self._in_attesa.pop(id(posto), None)
        if self._in_corso.get(posto.email) is posto:
            del self._in_corso[posto.email]

    def indirizzi_tracciati(self) -> set[str]:
        return self._indirizzi.chiavi()

    def coppie_tracciate(self) -> set[tuple[str, str]]:
        return self._coppie.chiavi()
