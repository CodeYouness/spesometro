"""Errori tipizzati dell'estrazione (SPEC §3.2): ogni modo di fallire è riconoscibile.

Chi chiama (il `Job`, ticket 10) può proporre l'inserimento a mano e contare la spesa: un
fallimento non è mai uno scontrino (o una pagina) vuoto. Gli stessi errori valgono per gli
scontrini e per le pagine di volantino. Gli errori portano il JSON grezzo già redatto (se il
modello ne ha scritto uno leggibile) e il costo speso, sommato sui tentativi fatti.

Regola ferma: nei messaggi e nelle rappresentazioni non entra nessun valore scritto dal modello,
solo nomi di campo e codici di errore. Per questo gli errori non si incatenano mai alla
`ValidationError` di Pydantic, che riporta i valori di ingresso.

Gli errori dell'SDK dopo i retry (429 esauriti, rete, 5xx) e i rifiuti prima della chiamata
(`ErroreImmagine`, `ErroreScontrinoTroppoLungo`) non passano di qui: salgono così come sono.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from pydantic import ValidationError

from spesometro_core.redazione import Json


@dataclass(frozen=True)
class Violazione:
    """Un campo che non passa la validazione: percorso con i punti e codice Pydantic, mai il
    valore."""

    percorso: str
    codice: str


def violazioni_di(errore: ValidationError) -> tuple[Violazione, ...]:
    """Le violazioni di una `ValidationError` senza i valori: solo percorso e codice."""
    return tuple(
        Violazione(".".join(str(parte) for parte in dettaglio["loc"]), dettaglio["type"])
        for dettaglio in errore.errors(
            include_url=False, include_context=False, include_input=False
        )
    )


class ErroreEstrazione(Exception):
    """Base: l'estrazione è fallita dopo la chiamata al modello.

    Le sottoclassi senza dettagli (rifiuto, troncamento) fissano solo `MESSAGGIO`.
    """

    MESSAGGIO = "estrazione fallita"

    def __init__(
        self,
        *,
        json_grezzo: Mapping[str, Json] | None,
        costo_usd: Decimal,
        tentativi: int,
        messaggio: str | None = None,
    ) -> None:
        super().__init__(messaggio or self.MESSAGGIO)
        self.json_grezzo = json_grezzo  # già redatto; None se il modello non ha scritto JSON
        self.costo_usd = costo_usd  # somma di tutti i tentativi fatti
        self.tentativi = tentativi


class OutputNonValido(ErroreEstrazione):
    """Il JSON non passa la validazione: fuori range, schema violato o non interpretabile.

    Vale per scontrini e per pagine di volantino. Per una pagina il JSON grezzo allegato non è
    redatto e i tentativi sono sempre 1; lo solleva solo una struttura sbagliata (non JSON, radice
    non oggetto, `offerte` mancante o non lista), mentre una singola offerta non valida è scartata.
    """

    def __init__(
        self,
        violazioni: tuple[Violazione, ...],
        *,
        json_grezzo: Mapping[str, Json] | None,
        costo_usd: Decimal,
        tentativi: int,
    ) -> None:
        elenco = "; ".join(f"{v.percorso or '(radice)'}: {v.codice}" for v in violazioni)
        super().__init__(
            json_grezzo=json_grezzo,
            costo_usd=costo_usd,
            tentativi=tentativi,
            messaggio=f"output del modello non valido ({len(violazioni)} violazioni): {elenco}",
        )
        self.violazioni = violazioni


class RifiutoDelModello(ErroreEstrazione):
    """Il modello ha rifiutato di rispondere (scontrino o pagina): il testo non è un risultato."""

    MESSAGGIO = "il modello ha rifiutato l'estrazione"


class RispostaTroncata(ErroreEstrazione):
    """La risposta (scontrino o pagina) si è fermata al limite di token: il JSON può essere
    tagliato."""

    MESSAGGIO = "risposta del modello troncata per limite di token"
