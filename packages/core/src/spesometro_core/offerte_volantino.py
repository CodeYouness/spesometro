"""Regole pure del salvataggio dei volantini (spec del salvataggio dei volantini, ADR 0023).

Impronta del volantino, dalla pagina estratta all'`Offer` da salvare (validità ereditata,
prezzo unitario mai stimato) e stato del volantino dai conteggi dei suoi `Job` di pagina.
Nessuna query e nessuna chiamata al modello.
"""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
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


SCALA_PREZZO_UNITARIO = Decimal("0.0001")
"""Scala di `Offer.prezzo_unitario` (`Numeric(10, 4)`)."""
PREZZO_UNITARIO_MASSIMO = Decimal("999999.9999")


def prezzo_unitario_derivato(
    offerta: OffertaVolantino,
) -> tuple[Decimal | None, UnitaBase | None]:
    """Prezzo unitario e unità da salvare: quelli stampati; se mancano, `prezzo_confezione /
    confezione_quantita` nell'unità della confezione, arrotondato alla scala della colonna.

    Mai calcolato con `multi_acquisto` (quello stampato è l'effettivo a `quantita_minima`), mai
    stimato senza la confezione: in quei casi resta nullo e l'offerta è fuori dai confronti.
    Anche un risultato che la colonna non rappresenta (zero dopo l'arrotondamento, oltre il
    massimo) resta nullo.
    """
    if offerta.prezzo_unitario is not None:
        return offerta.prezzo_unitario, offerta.unita
    if (
        offerta.condizione is CondizioneOfferta.MULTI_ACQUISTO
        or offerta.confezione_quantita is None
        or offerta.confezione_unita is None
    ):
        return None, None
    derivato = (offerta.prezzo_confezione / offerta.confezione_quantita).quantize(
        SCALA_PREZZO_UNITARIO, rounding=ROUND_HALF_UP
    )
    if not SCALA_PREZZO_UNITARIO <= derivato <= PREZZO_UNITARIO_MASSIMO:
        return None, None
    return derivato, offerta.confezione_unita


def validita_offerta(
    offerta: OffertaVolantino, validita_volantino: tuple[date, date]
) -> tuple[date, date]:
    """Le date stampate valgono per l'offerta, quelle che mancano vengono dal `Flyer`. Una sola
    data stampata fuori dal volantino non inverte la validità: l'offerta vale quel giorno."""
    da = offerta.validita_da or validita_volantino[0]
    a = offerta.validita_a or validita_volantino[1]
    if da > a:
        if offerta.validita_da is None:
            da = a
        else:
            a = da
    return da, a


def offerta_da_salvare(
    offerta: OffertaVolantino, *, validita_volantino: tuple[date, date]
) -> OffertaDaSalvare:
    """L'offerta validata della pagina come va salvata: validità (`validita_offerta`) e prezzo
    unitario (`prezzo_unitario_derivato`) decisi qui, il resto così come letto."""
    da, a = validita_offerta(offerta, validita_volantino)
    prezzo_unitario, unita = prezzo_unitario_derivato(offerta)
    return OffertaDaSalvare(
        testo_grezzo=offerta.testo_grezzo,
        marca=offerta.marca,
        prezzo_confezione=offerta.prezzo_confezione,
        prezzo_unitario=prezzo_unitario,
        unita=unita,
        confezione_quantita=offerta.confezione_quantita,
        confezione_unita=offerta.confezione_unita,
        prezzo_barrato=offerta.prezzo_barrato,
        sconto_dichiarato=offerta.sconto_dichiarato,
        validita_da=da,
        validita_a=a,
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
