"""Testi delle pagine dei volantini: funzioni pure, testate in CI."""

from datetime import date
from decimal import Decimal

from spesometro_core import Catena, TipoVolantino
from spesometro_core.offerte_volantino import StatoVolantino
from spesometro_db.volantini import ConteggiPagine

from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA

NOMI_TIPO = {TipoVolantino.SETTIMANALE: "settimanale", TipoVolantino.CATALOGO: "catalogo"}
NOMI_TIPO_TESTO = {t.value: n for t, n in NOMI_TIPO.items()}


def testo_stato(stato: StatoVolantino, fallite: int = 0) -> str:
    match stato:
        case StatoVolantino.NON_INCLUSO:
            return "Non incluso: nessuna offerta estratta"
        case StatoVolantino.IN_LAVORAZIONE:
            return "In lavorazione"
        case StatoVolantino.COMPLETATO:
            return "Completato"
        case StatoVolantino.COMPLETATO_CON_FALLITE:
            return f"Completato con {testo_pagine_fallite(fallite)}"


def nome_catena(catena: str) -> str:
    try:
        return NOMI_CATENA[Catena(catena)]
    except ValueError:
        return catena


def data_breve(giorno: date) -> str:
    return giorno.strftime("%d/%m/%Y")


def testo_validita(da: date, a: date) -> str:
    return f"dal {data_breve(da)} al {data_breve(a)}"


def testo_avanzamento(pagine: ConteggiPagine) -> str:
    """«Pagine estratte: 3 su 5», con le fallite se ce ne sono."""
    testo = f"Pagine estratte: {pagine.fatte} su {pagine.totale}"
    if pagine.fallite:
        testo += f" ({testo_pagine_fallite(pagine.fallite)})"
    return testo


def testo_pagine_fallite(numero: int) -> str:
    return f"{numero} {'pagina fallita' if numero == 1 else 'pagine fallite'}"


def testo_costo(costo_usd: Decimal) -> str:
    """Il costo in dollari con due decimali (mai sotto un centesimo se c'è un costo)."""
    if 0 < costo_usd < Decimal("0.01"):
        return "meno di 0,01 USD"
    return f"{costo_usd.quantize(Decimal('0.01')):.2f} USD".replace(".", ",")


def testo_scartate(scartate: dict[str, int]) -> str | None:
    """Le offerte scartate dall'estrazione: «4 offerte scartate (prezzi incoerenti: 3, …)»."""
    totale = sum(scartate.values())
    if not totale:
        return None
    motivi = ", ".join(
        f"{NOMI_MOTIVO.get(motivo, motivo)}: {n}" for motivo, n in sorted(scartate.items())
    )
    parola = "offerta scartata" if totale == 1 else "offerte scartate"
    return f"{totale} {parola} ({motivi})"


NOMI_MOTIVO = {
    "prezzi_incoerenti": "prezzi che non tornano",
    "non_valida": "dati fuori dai limiti",
}
