"""Regole pure del salvataggio dei volantini (spec del salvataggio dei volantini, ADR 0023).

Impronta del volantino, dalla pagina estratta all'`Offer` da salvare (validità ereditata,
prezzo unitario mai stimato) e stato del volantino dai conteggi dei suoi `Job` di pagina.
Nessuna query e nessuna chiamata al modello.
"""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from spesometro_core.enumerazioni import CondizioneOfferta, UnitaBase
from spesometro_core.volantino import OffertaVolantino


def impronta_pdf(contenuto: bytes) -> str:
    """`Flyer.sha256` di un PDF: lo SHA-256 del file."""
    return hashlib.sha256(contenuto).hexdigest()


def impronta_immagini(pagine: Iterable[bytes]) -> str:
    """`Flyer.sha256` di un insieme di immagini: lo SHA-256 della concatenazione degli SHA-256
    (esadecimali) delle pagine nell'ordine caricato. Lo stesso insieme in un altro ordine è un
    altro volantino."""
    concatenate = "".join(hashlib.sha256(pagina).hexdigest() for pagina in pagine)
    return hashlib.sha256(concatenate.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class OffertaDaSalvare:
    """I valori di una `Offer` letti dalla pagina, senza utente, volantino e provenienza."""

    testo_grezzo: str
    marca: str | None
    prezzo_confezione: Decimal
    prezzo_unitario: Decimal | None
    unita: UnitaBase | None
    confezione_quantita: Decimal | None
    confezione_unita: UnitaBase | None
    prezzo_barrato: Decimal | None
    sconto_dichiarato: Decimal | None
    validita_da: date
    validita_a: date
    condizione: CondizioneOfferta
    quantita_minima: int | None
    limite_pezzi: int | None


def offerta_da_salvare(
    offerta: OffertaVolantino, *, validita_volantino: tuple[date, date]
) -> OffertaDaSalvare:
    """L'offerta validata della pagina come va salvata: le date stampate valgono per lei, quelle
    che mancano vengono dal `Flyer`."""
    da, a = validita_volantino
    return OffertaDaSalvare(
        testo_grezzo=offerta.testo_grezzo,
        marca=offerta.marca,
        prezzo_confezione=offerta.prezzo_confezione,
        prezzo_unitario=offerta.prezzo_unitario,
        unita=offerta.unita,
        confezione_quantita=offerta.confezione_quantita,
        confezione_unita=offerta.confezione_unita,
        prezzo_barrato=offerta.prezzo_barrato,
        sconto_dichiarato=offerta.sconto_dichiarato,
        validita_da=offerta.validita_da or da,
        validita_a=offerta.validita_a or a,
        condizione=offerta.condizione,
        quantita_minima=offerta.quantita_minima,
        limite_pezzi=offerta.limite_pezzi,
    )


class StatoVolantino(StrEnum):
    """Stato di un volantino, derivato dai suoi `Job` di pagina (ADR 0023, punto 5)."""

    NON_INCLUSO = "non_incluso"
    IN_LAVORAZIONE = "in_lavorazione"
    COMPLETATO = "completato"
    COMPLETATO_CON_FALLITE = "completato_con_fallite"


def stato_volantino(*, incluso: bool, totale: int, fatte: int, fallite: int) -> StatoVolantino:
    """Lo stato dai conteggi dei `Job` di pagina: in lavorazione finché una pagina è in coda o
    in estrazione; poi completato, con o senza pagine fallite. Un volantino non incluso non ha
    pagine da estrarre."""
    if not incluso:
        return StatoVolantino.NON_INCLUSO
    if fatte + fallite < totale:
        return StatoVolantino.IN_LAVORAZIONE
    return StatoVolantino.COMPLETATO_CON_FALLITE if fallite else StatoVolantino.COMPLETATO
