"""Errori tipizzati dell'estrazione (SPEC §3.2): ogni modo di fallire è riconoscibile.

Chi chiama (il `Job`, ticket 10) può proporre l'inserimento a mano e contare la spesa: un
fallimento non è mai uno scontrino vuoto. Gli errori portano il JSON grezzo già redatto (se il
modello ne ha scritto uno leggibile) e il costo speso, sommato sui tentativi fatti.

Regola ferma: nei messaggi e nelle rappresentazioni non entra nessun valore scritto dal modello,
solo nomi di campo e codici di errore. Per questo gli errori non si incatenano mai alla
`ValidationError` di Pydantic, che riporta i valori di ingresso.

Gli errori dell'SDK dopo i retry (429 esauriti, rete, 5xx) e i rifiuti prima della chiamata
(`ErroreImmagine`, `ErroreScontrinoTroppoLungo`) non passano di qui: salgono così come sono.
"""

from collections.abc import Mapping
from decimal import Decimal

from spesometro_core.redazione import Json


class ErroreEstrazione(Exception):
    """Base: l'estrazione è fallita dopo la chiamata al modello."""

    def __init__(
        self,
        messaggio: str,
        *,
        json_grezzo: Mapping[str, Json] | None,
        costo_usd: Decimal,
        tentativi: int,
    ) -> None:
        super().__init__(messaggio)
        self.json_grezzo = json_grezzo  # già redatto; None se il modello non ha scritto JSON
        self.costo_usd = costo_usd  # somma di tutti i tentativi fatti
        self.tentativi = tentativi


class OutputNonValido(ErroreEstrazione):
    """Il JSON non passa la validazione: fuori range, schema violato o non interpretabile."""

    def __init__(
        self,
        violazioni: tuple[tuple[str, str], ...],
        *,
        json_grezzo: Mapping[str, Json] | None,
        costo_usd: Decimal,
        tentativi: int,
    ) -> None:
        elenco = "; ".join(f"{percorso or '(radice)'}: {codice}" for percorso, codice in violazioni)
        super().__init__(
            f"output del modello non valido ({len(violazioni)} violazioni): {elenco}",
            json_grezzo=json_grezzo,
            costo_usd=costo_usd,
            tentativi=tentativi,
        )
        # (percorso del campo con i punti, codice Pydantic): mai i valori.
        self.violazioni = violazioni


class RifiutoDelModello(ErroreEstrazione):
    """Il modello ha rifiutato di rispondere: il testo non è un risultato."""

    def __init__(
        self, *, json_grezzo: Mapping[str, Json] | None, costo_usd: Decimal, tentativi: int
    ) -> None:
        super().__init__(
            "il modello ha rifiutato l'estrazione",
            json_grezzo=json_grezzo,
            costo_usd=costo_usd,
            tentativi=tentativi,
        )


class RispostaTroncata(ErroreEstrazione):
    """La risposta si è fermata al limite di token: il JSON può essere tagliato."""

    def __init__(
        self, *, json_grezzo: Mapping[str, Json] | None, costo_usd: Decimal, tentativi: int
    ) -> None:
        super().__init__(
            "risposta del modello troncata per limite di token",
            json_grezzo=json_grezzo,
            costo_usd=costo_usd,
            tentativi=tentativi,
        )
