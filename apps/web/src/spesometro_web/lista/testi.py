"""Testi della pagina `/lista`: funzioni pure sui dati JSON della proposta, senza NiceGUI."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from spesometro_core import Catena, UnitaBase
from spesometro_core.lista import euro_testo

TESTO_LISTA_VUOTA = "Niente da comprare nei prossimi 7 giorni"
TESTO_NON_DISPONIBILE = "La lista non si può preparare ora: riprova tra poco."
TESTO_PREPARA = "Prepara la lista"
TESTO_NESSUNA_PROPOSTA = (
    "Prepara la lista: parte da ciò che sta finendo, cerca i prezzi nelle catene e la divide "
    "solo se il viaggio conviene. La approvi tu."
)
TESTO_COPIATA = "Lista copiata"
TESTO_APPROVATA = "Lista approvata"
TESTO_SCARTATA = "Proposta scartata"
TESTO_NON_SALVATA = "La proposta era già stata sostituita: guarda quella nuova."
TESTO_PREZZO_SCONOSCIUTO = "prezzo sconosciuto"
TESTO_SCORTA_EXTRA = "scorta extra"
TESTO_DA_VERIFICARE = "offerta da verificare (allergie)"
TESTO_NE_HO_ANCORA = "Ne ho ancora"
TESTO_DOMANDA_NON_LO_COMPRO = "Non ti serve o non lo vuoi più?"
TESTO_PER_ORA_NO = "Per ora no"
TESTO_NON_LO_COMPRO_PIU = "Non lo compro più"
TESTO_PROPOSTA = "Proposta da approvare: tratteggiata finché non dici sì"
TESTO_APPROVO = "Approvo la lista"
TESTO_FEEDBACK_NON_SALVATO = "Non sono riuscito a salvarlo: riprova tra poco."


def testo_spiega_non_lo_compro(nome: str) -> str:
    """Sotto la domanda del dialogo: cosa fanno le due risposte."""
    return (
        f"È la seconda volta di seguito che dici di avere ancora «{nome}». «Per ora no» te lo "
        "ripropone tra una settimana; «Non lo compro più» lo toglie dalla lista finché non lo "
        "ricompri."
    )


NOMI_CATENA = {
    Catena.LIDL: "Lidl",
    Catena.EUROSPIN: "Eurospin",
    Catena.COOP: "Coop",
    Catena.ALTRA: "Altro negozio",
}
_FONTI = {
    "offerta": "in offerta",
    "ultimo_pagato": "ultimo prezzo pagato qui",
    "riferimento": "quanto lo paghi di solito",
}
_MISURE = {"kg": "€/kg", "L": "€/L", "pezzo": "€ a pezzo", "confezione": "€ a confezione"}
_ITALIA = ZoneInfo("Europe/Rome")


def nome_catena(valore: str) -> str:
    return NOMI_CATENA[Catena(valore)]


def numero(valore: Decimal) -> str:
    """Con la virgola e senza zeri inutili: 2.0 → 2; 1.50 → 1,5."""
    if valore == valore.to_integral_value():
        return str(valore.quantize(Decimal(1)))
    return str(valore.normalize()).replace(".", ",")


def testo_unita_riga(riga: Mapping[str, Any]) -> str:
    """L'unità della riga accordata alla quantità: «pezzo» per 1, «pezzi» altrimenti."""
    unita = str(riga.get("unita_base", ""))
    if unita == UnitaBase.PEZZO.value:
        return "pezzo" if Decimal(str(riga.get("quantita", "0"))) == 1 else "pezzi"
    return unita


def testo_quantita_riga(riga: Mapping[str, Any]) -> str:
    """«3 pezzi», «1 pezzo», «1,5 L» (rifiniture 12)."""
    return f"{numero(Decimal(str(riga.get('quantita', '0'))))} {testo_unita_riga(riga)}".strip()


def testo_prezzo(riga: Mapping[str, Any]) -> str:
    """«0,89 €/L, in offerta» o «prezzo sconosciuto»."""
    if riga.get("prezzo") is None:
        return TESTO_PREZZO_SCONOSCIUTO
    prezzo = euro_testo(Decimal(riga["prezzo"])).removesuffix(" €")
    return f"{prezzo} {_MISURE[riga['misura']]}, {_FONTI[riga['fonte']]}"


def testo_costo(riga: Mapping[str, Any]) -> str | None:
    return None if riga.get("costo") is None else euro_testo(Decimal(riga["costo"]))


def righe_per_catena(proposta: Mapping[str, Any]) -> list[tuple[str, list[Mapping[str, Any]]]]:
    """Le righe divise per catena, nell'ordine delle catene della proposta; solo catene con
    righe. Senza `catene` (la lista approvata salva solo le righe) l'ordine è quello in cui le
    catene compaiono nelle righe."""
    sezioni = []
    catene = proposta.get("catene") or list(
        dict.fromkeys(r["catena"] for r in proposta.get("righe", []))
    )
    for catena in catene:
        righe = [r for r in proposta.get("righe", []) if r["catena"] == catena]
        if righe:
            sezioni.append((catena, righe))
    return sezioni


def totale_catena(righe: list[Mapping[str, Any]]) -> str:
    return euro_testo(sum((Decimal(r["costo"]) for r in righe if r.get("costo")), Decimal(0)))


def testo_totale(proposta: Mapping[str, Any]) -> str:
    testo = f"Totale stimato: {euro_testo(Decimal(proposta['totale']))}"
    risparmio = Decimal(proposta.get("risparmio") or "0")
    if risparmio > 0:
        testo += f", risparmi {euro_testo(risparmio)}"
    return testo


def testo_approvata_da_te(quando: datetime) -> str:
    return f"Approvata da te, {quando.astimezone(_ITALIA):%d/%m/%Y alle %H:%M}"


def testo_ruolo_catena(proposta: Mapping[str, Any], catena: str) -> str:
    """«abituale» per la catena di sempre, «+1 viaggio» per le altre."""
    return "abituale" if proposta.get("abituale") == catena else "+1 viaggio"


def quantita_valida(testo: str) -> Decimal | None:
    """Un numero finito ≥ 0, con la virgola o il punto (0 vale «togli»); altrimenti `None`."""
    try:
        valore = Decimal(testo.replace(",", "."))
    except InvalidOperation:
        return None
    return valore if valore.is_finite() and valore >= 0 else None


def testo_quantita_non_valida(testo: str, nome: str) -> str:
    scritto = f"«{testo}»" if testo else "un campo vuoto"
    return f"Quantità non valida per {nome}: {scritto}. Scrivi un numero, per esempio 2 o 1,5."
