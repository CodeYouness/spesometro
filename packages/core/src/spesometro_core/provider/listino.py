"""Listino dei modelli: dollari per milione di token (SPEC §3.2). Una voce per modello.

Chi aggiunge un provider aggiunge qui la sua voce. Il costo si calcola dai token con `Decimal`.
"""

from dataclasses import dataclass
from decimal import Decimal

MILIONE = Decimal(1_000_000)


@dataclass(frozen=True)
class PrezzoModello:
    ingresso_per_mtok: Decimal
    uscita_per_mtok: Decimal
    # Tariffa maggiore oltre una soglia di token di prompt (None = tariffa unica).
    soglia_prompt: int | None = None
    ingresso_oltre_soglia_per_mtok: Decimal | None = None
    uscita_oltre_soglia_per_mtok: Decimal | None = None


class ModelloSenzaListino(KeyError):
    """Il modello non ha una voce nel listino: aggiungerla, mai stimare il costo a occhio."""


LISTINO: dict[str, PrezzoModello] = {
    "claude-haiku-5-5": PrezzoModello(
        ingresso_per_mtok=Decimal("0.10"),
        uscita_per_mtok=Decimal("0.50"),
        soglia_prompt=100_000,
        ingresso_oltre_soglia_per_mtok=Decimal("0.50"),
        uscita_oltre_soglia_per_mtok=Decimal("2.50"),
    ),
    # Sonnet e Opus solo per i confronti dell'eval (5/12), non in produzione (ADR 0002).
    "claude-sonnet-5-5": PrezzoModello(
        ingresso_per_mtok=Decimal("2.00"),
        uscita_per_mtok=Decimal("10.00"),
    ),
    "claude-opus-5-5": PrezzoModello(
        ingresso_per_mtok=Decimal("4.00"),
        uscita_per_mtok=Decimal("20.00"),
    ),
    "mistral-small-2603": PrezzoModello(
        ingresso_per_mtok=Decimal("0.15"),
        uscita_per_mtok=Decimal("0.60"),
    ),
    # Embedding della chat (ADR 0031): solo ingresso, 0,10 $ per milione di token (pagina prezzi
    # di Mistral verificata il 7/12/2026). La risposta può nominare il modello senza la data:
    # stessa voce per i due nomi.
    "mistral-embed-2312": PrezzoModello(
        ingresso_per_mtok=Decimal("0.10"),
        uscita_per_mtok=Decimal("0"),
    ),
    "mistral-embed": PrezzoModello(
        ingresso_per_mtok=Decimal("0.10"),
        uscita_per_mtok=Decimal("0"),
    ),
}


def costo_usd(modello: str, token_ingresso: int, token_uscita: int) -> Decimal:
    try:
        prezzo = LISTINO[modello]
    except KeyError:
        raise ModelloSenzaListino(modello) from None
    ingresso, uscita = prezzo.ingresso_per_mtok, prezzo.uscita_per_mtok
    if prezzo.soglia_prompt is not None and token_ingresso > prezzo.soglia_prompt:
        ingresso = prezzo.ingresso_oltre_soglia_per_mtok or ingresso
        uscita = prezzo.uscita_oltre_soglia_per_mtok or uscita
    return (token_ingresso * ingresso + token_uscita * uscita) / MILIONE
