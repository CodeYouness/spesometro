"""Testi delle pagine dei volantini: funzioni pure, testate in CI."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from spesometro_core import Catena, TipoVolantino
from spesometro_core.offerte_volantino import StatoVolantino
from spesometro_db.volantini import ConteggiPagine, OffertaLetta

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


# --- `/offerte` ------------------------------------------------------------------------------

ORDINE_CATENE = (Catena.LIDL, Catena.EUROSPIN, Catena.COOP)
NOMI_CONDIZIONE = {"carta_fedelta": "con carta fedeltà", "multi_acquisto": "multi-acquisto"}
SIMBOLO_UNITA = {"kg": "kg", "L": "l", "pezzo": "pezzo"}
NESSUN_VALORE = "—"


def euro(importo: Decimal) -> str:
    return f"{importo:.2f}".replace(".", ",") + " €"


def testo_con_marca(testo_grezzo: str, marca: str | None) -> str:
    """Il testo con la marca davanti, se c'è e non è già nel testo."""
    if marca and marca.casefold() not in testo_grezzo.casefold():
        return f"{marca} — {testo_grezzo}"
    return testo_grezzo


def testo_prezzo_unitario(prezzo: Decimal | None, unita: str | None) -> str:
    """«2,58 €/kg»; «—» senza prezzo unitario (l'offerta è fuori dai confronti)."""
    if prezzo is None:
        return NESSUN_VALORE
    testo = euro(prezzo.quantize(Decimal("0.01")))
    return f"{testo}/{SIMBOLO_UNITA.get(unita, unita)}" if unita else testo


def testo_condizione(condizione: str, quantita_minima: int | None, limite_pezzi: int | None) -> str:
    """«con carta fedeltà», «multi-acquisto da 2», «max 4 pezzi»; «—» se nessuna."""
    parti = []
    nome = NOMI_CONDIZIONE.get(condizione)
    if nome:
        parti.append(f"{nome} da {quantita_minima}" if quantita_minima else nome)
    elif quantita_minima:
        parti.append(f"da {quantita_minima} pezzi")
    if limite_pezzi:
        parti.append(f"max {limite_pezzi} {'pezzo' if limite_pezzi == 1 else 'pezzi'}")
    return ", ".join(parti) or NESSUN_VALORE


def testo_confidenza(confidenza: Decimal | None) -> str:
    return NESSUN_VALORE if confidenza is None else f"{confidenza:.2f}".replace(".", ",")


def offerte_per_catena[T: OffertaLetta](
    offerte: Sequence[T], *, tutte: bool
) -> list[tuple[str, list[T]]]:
    """Le offerte divise per catena nell'ordine Lidl, Eurospin, Coop (le catene vuote fuori);
    di default solo quelle con gruppo, con `tutte` anche le altre. Dentro una catena per nome
    del gruppo, poi per testo; le non mappate in fondo."""
    scelte = [o for o in offerte if tutte or o.group_id is not None]
    divise: list[tuple[str, list[T]]] = []
    for catena in ORDINE_CATENE:
        della_catena = sorted(
            (o for o in scelte if o.catena == catena.value),
            key=lambda o: (
                o.nome_gruppo is None,
                (o.nome_gruppo or "").casefold(),
                o.testo_grezzo.casefold(),
                str(o.id),
            ),
        )
        if della_catena:
            divise.append((catena.value, della_catena))
    return divise
