"""Testi delle pagine dei volantini: funzioni pure, testate in CI."""

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from spesometro_core import Catena, TipoVolantino
from spesometro_core.offerte_volantino import StatoVolantino
from spesometro_core.verdetto import Etichetta, Misura, Modo, Verdetto
from spesometro_db.volantini import ConteggiPagine, OffertaLetta

from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA
from spesometro_web.stile.verdetto import percentuale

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


def titolo_volantino(catena: str, insegna: str | None) -> str:
    """«Coop — Coop Alleanza 3.0»; l'insegna uguale alla catena non si ripete («Coop»)."""
    nome = nome_catena(catena)
    if insegna and insegna.strip().casefold() != nome.casefold():
        return f"{nome} — {insegna.strip()}"
    return nome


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


def testo_riusate(offerte: int) -> str:
    """Al posto dell'avanzamento, per un volantino nato dal riuso della lettura (ADR 0036)."""
    return f"Offerte riusate da una lettura già fatta: {offerte} (nessuna pagina riletta)"


def testo_pagine_fallite(numero: int) -> str:
    return f"{numero} {'pagina fallita' if numero == 1 else 'pagine fallite'}"


def testo_senza_file(numero: int, *, si_ricarica: bool) -> str:
    """Le pagine fallite che non si possono riprovare: il file si tiene al più 7 giorni.
    `si_ricarica`: il caricamento dei volantini è acceso, quindi la via d'uscita esiste."""
    if numero == 1:
        testo = "1 pagina non letta: il file non c'è più."
    else:
        testo = f"{numero} pagine non lette: i file non ci sono più."
    if si_ricarica:
        testo += (
            " Per rileggere il volantino va eliminato, con le offerte già salvate, e ricaricato."
        )
    return testo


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


# --- Verdetto (ticket 04 di `verdetto-offerte`, ADR 0024) -----------------------------------

TESTI_ETICHETTA = {
    Etichetta.CONVIENE: "Conviene",
    Etichetta.NELLA_NORMA: "Nella norma",
    Etichetta.NON_CONVIENE: "Non conviene",
    Etichetta.STORICO_INSUFFICIENTE: "Storico insufficiente",
    Etichetta.NON_CONFRONTABILE: "Non confrontabile",
    Etichetta.ANOMALO: "Prezzo anomalo, controlla l'abbinamento",
    Etichetta.SOLO_SCONTO: "Multi-acquisto: solo lo sconto dichiarato",
    Etichetta.SERVE_CARTA: "Serve la carta fedeltà",
}
TESTO_PIU_BASSA = "Il più basso tra le catene questa settimana"
TESTO_ABBINAMENTO_AUTOMATICO = "Abbinamento automatico"
TESTO_A_CONFEZIONE = "confronto a confezione"
MISURA_DEL_RIFERIMENTO = {
    Misura.PEZZO: "a pezzo",
    Misura.CONFEZIONE: "a confezione",
    Misura.KG: "al kg",
    Misura.L: "al litro",
}


def testo_confezione(quantita: Decimal | None, unita: str | None) -> str | None:
    """«500 g», «1,5 l», «6 pezzi»; `None` se manca. Sotto il kg e il litro in g e ml."""
    if quantita is None or unita is None:
        return None
    if unita in ("kg", "L") and quantita < 1:
        piccola = "g" if unita == "kg" else "ml"
        return f"{(quantita * 1000).normalize():f}".replace(".", ",") + f" {piccola}"
    numero = f"{quantita.normalize():f}".replace(".", ",")
    if unita == "pezzo":
        return f"{numero} {'pezzo' if quantita == 1 else 'pezzi'}"
    return f"{numero} {SIMBOLO_UNITA[unita]}"


def testo_riferimento(verdetto: Verdetto) -> str | None:
    """«tu paghi di solito 1,29 € a confezione»; `None` senza prezzo di riferimento."""
    if verdetto.prezzo_di_riferimento is None or verdetto.prezzo_confrontato is None:
        return None
    prezzo = euro(verdetto.prezzo_di_riferimento.quantize(Decimal("0.01"), ROUND_HALF_UP))
    return (
        f"tu paghi di solito {prezzo} {MISURA_DEL_RIFERIMENTO[verdetto.prezzo_confrontato.misura]}"
    )


def testo_verdetto(verdetto: Verdetto) -> str:
    """«Conviene: −18% rispetto a quanto lo paghi di solito (tu paghi di solito 1,29 € a
    confezione, confronto a confezione)»; per le etichette senza scarto solo il loro testo."""
    testo = TESTI_ETICHETTA[verdetto.etichetta]
    if verdetto.scarto is None or verdetto.etichetta is Etichetta.ANOMALO:
        return testo
    dettagli = [testo_riferimento(verdetto)]
    if verdetto.prezzo_confrontato and verdetto.prezzo_confrontato.modo is Modo.A_CONFEZIONE:
        dettagli.append(TESTO_A_CONFEZIONE)
    tra_parentesi = ", ".join(d for d in dettagli if d)
    scarto = f"{percentuale(verdetto.scarto)} rispetto a quanto lo paghi di solito"
    return f"{testo}: {scarto} ({tra_parentesi})" if tra_parentesi else f"{testo}: {scarto}"


def testo_sconto_dichiarato(sconto: Decimal | None) -> str | None:
    if sconto is None:
        return None
    return f"sconto dichiarato −{sconto.normalize():f}".replace(".", ",") + "%"
