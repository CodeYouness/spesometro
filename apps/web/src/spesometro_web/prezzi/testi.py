"""Testi e ordini della pagina `/prezzi`: funzioni pure, testate senza NiceGUI.

I conti sono di `spesometro_core.indice_prezzi`; qui solo come si mostrano.
"""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from spesometro_core import LivelloConfidenza
from spesometro_core.indice_prezzi import (
    COPERTURA_MINIMA,
    GRUPPI_MINIMI,
    AndamentoPrezzi,
    Confronto,
    GruppoConfrontato,
    Periodo,
    StoricoCorto,
)
from spesometro_core.lista import NOMI_CATENA

from spesometro_web.salvataggio.vista_bozza import euro, testo_data
from spesometro_web.stile.verdetto import Segno, percentuale

TITOLO = "I tuoi prezzi"
TESTO_VUOTO = "Ancora nessun acquisto: carica uno scontrino e da lì si comincia a contare."
TESTO_NON_DISPONIBILE = "I tuoi prezzi non si possono leggere ora: riprova tra poco."
TESTO_NESSUN_CONFRONTO = (
    "Nessun prodotto comprato in tutti e due i periodi, nella stessa catena e senza sconto."
)
TESTO_DA_CONTROLLARE = "Da controllare"
SPIEGAZIONE_DA_CONTROLLARE = (
    "Prezzo più che raddoppiato o meno che dimezzato: di solito è un altro formato o un "
    "abbinamento sbagliato. Non entrano nel conto."
)
COME_SI_CALCOLA = (
    "Si confronta lo stesso prodotto nella stessa catena, con le quantità che compravi allora. "
    "Cambiare marca o negozio non conta, e nemmeno gli sconti stampati sullo scontrino. Due "
    "cose non si possono vedere: una confezione rimpicciolita con lo stesso nome, e una "
    "promozione che lo scontrino stampa come prezzo pieno."
)
TESTO_AUMENTATI = "Aumentati"
TESTO_UGUALI = "Uguali"
TESTO_CALATI = "Calati"

_GIORNI_IN_UN_MESE = Decimal("30.44")


def _arrotonda(valore: Decimal, passo: str) -> Decimal:
    return valore.quantize(Decimal(passo), rounding=ROUND_HALF_UP)


def testo_variazione(variazione: Decimal, confidenza: LivelloConfidenza) -> str:
    """«+4,2%»; con confidenza bassa all'intero: «circa +4%»."""
    if confidenza is LivelloConfidenza.BASSA:
        return f"circa {percentuale(variazione)}"
    decimi = _arrotonda(variazione * 100, "0.1")
    if decimi == 0:
        return "0%"
    segno = "+" if decimi > 0 else "−"
    return f"{segno}{abs(decimi)}%".replace(".", ",")


def testo_distanza(andamento: AndamentoPrezzi) -> str:
    """«in 5 mesi» tra gli inizi dei due periodi; «in un anno» solo nella stessa stagione."""
    if andamento.a_un_anno:
        return "in un anno"
    giorni = (andamento.adesso.dal - andamento.allora.dal).days
    return f"in {_arrotonda(giorni / _GIORNI_IN_UN_MESE, '1')} mesi"


def titolo_prezzi(andamento: AndamentoPrezzi) -> str:
    if andamento.indice is None or andamento.confidenza is None:
        return TITOLO
    variazione = testo_variazione(andamento.indice.variazione, andamento.confidenza)
    return f"{TITOLO}: {variazione} {testo_distanza(andamento)}"


def testo_paniere(andamento: AndamentoPrezzi) -> str | None:
    """Le stesse cose in euro; `None` sotto le soglie."""
    if andamento.indice is None:
        return None
    return (
        "Le cose che si possono confrontare, nelle quantità di 8 settimane, costavano "
        f"{euro(andamento.indice.costo_allora)}. Ai prezzi di adesso: "
        f"{euro(andamento.indice.costo_adesso)}."
    )


def testo_senza_stagione(andamento: AndamentoPrezzi) -> str | None:
    if andamento.indice_senza_stagione is None or andamento.confidenza is None:
        return None
    variazione = testo_variazione(andamento.indice_senza_stagione.variazione, andamento.confidenza)
    return f"Senza frutta e verdura, che cambiano con la stagione: {variazione}."


def testo_sotto_soglia(andamento: AndamentoPrezzi) -> str:
    """Perché la percentuale non c'è ancora."""
    return (
        f"Per una percentuale servono almeno {GRUPPI_MINIMI} voci e il "
        f"{_intero(COPERTURA_MINIMA)}% di quello che spendevi allora. Per ora: "
        f"{testo_voci(len(andamento.gruppi))}, il {_intero(andamento.copertura)}%."
    )


def testo_storico_corto(corto: StoricoCorto) -> str:
    return (
        "Si confrontano 8 settimane con altre 8. Il tuo primo scontrino è del "
        f"{testo_data(corto.primo_acquisto)}: il primo confronto si potrà fare dal "
        f"{testo_data(corto.possibile_dal)}."
    )


def testo_periodo(periodo: Periodo) -> str:
    return f"{testo_data(periodo.dal)} – {testo_data(periodo.al)}"


def testo_periodi(andamento: AndamentoPrezzi) -> str:
    return f"Allora: {testo_periodo(andamento.allora)} · Adesso: {testo_periodo(andamento.adesso)}"


def testo_copertura(andamento: AndamentoPrezzi) -> str:
    return (
        f"dai tuoi scontrini · {testo_voci(len(andamento.gruppi))}, il "
        f"{_intero(andamento.copertura)}% della spesa di allora"
    )


def testo_voci(quante: int) -> str:
    return "1 voce" if quante == 1 else f"{quante} voci"


def _intero(frazione: Decimal) -> int:
    """Per difetto: sotto soglia non si legge mai «30%»."""
    return int(frazione * 100)


def testo_prezzi(confronto: Confronto) -> str:
    """«1,09 € → 1,15 €», al kg per i prodotti a peso."""
    unita = "/kg" if confronto.prodotto.a_peso else ""
    allora = euro(_arrotonda(confronto.prezzo_allora, "0.01"))
    adesso = euro(_arrotonda(confronto.prezzo_adesso, "0.01"))
    return f"{allora}{unita} → {adesso}{unita}"


def testo_confronto(confronto: Confronto) -> str:
    """Dopo il nome del prodotto: «Lidl · 1,09 € → 1,15 €»."""
    return f"{NOMI_CATENA[confronto.catena]} · {testo_prezzi(confronto)}"


def testo_differenza(gruppo: GruppoConfrontato) -> str:
    """Quanto pesa sul conto: «+0,24 €»."""
    differenza = _arrotonda(gruppo.paniere.differenza, "0.01")
    if differenza == 0:
        return euro(Decimal("0.00"))
    return f"{'+' if differenza > 0 else '−'}{euro(abs(differenza))}"


def segno_della_variazione(variazione: Decimal) -> Segno:
    """Lo stesso arrotondamento della percentuale accanto: mai «▲ 0%»."""
    testo = percentuale(variazione)
    if testo == "0%":
        return Segno.PARI
    return Segno.SU if variazione > 0 else Segno.GIU


def sezioni(gruppi: Iterable[GruppoConfrontato]) -> list[tuple[str, list[GruppoConfrontato]]]:
    """I gruppi (già in ordine) in aumentati, uguali e calati; i calati dal calo più forte. Solo
    le sezioni con righe."""
    per_segno: dict[Segno, list[GruppoConfrontato]] = {
        Segno.SU: [],
        Segno.PARI: [],
        Segno.GIU: [],
    }
    for g in gruppi:
        per_segno[segno_della_variazione(g.paniere.variazione)].append(g)
    tutte = [
        (TESTO_AUMENTATI, per_segno[Segno.SU]),
        (TESTO_CALATI, per_segno[Segno.GIU][::-1]),
        (TESTO_UGUALI, per_segno[Segno.PARI]),
    ]
    return [(nome, della_sezione) for nome, della_sezione in tutte if della_sezione]
