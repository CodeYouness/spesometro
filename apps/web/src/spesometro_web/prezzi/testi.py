"""Testi e ordini della pagina `/prezzi`: funzioni pure, testate senza NiceGUI.

I conti sono di `spesometro_core.indice_prezzi`; qui solo come si mostrano.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from spesometro_core import LivelloConfidenza
from spesometro_core.indice_prezzi import (
    COPERTURA_MINIMA,
    GRUPPI_MINIMI,
    AndamentoPrezzi,
    Confronto,
    GruppoConfrontato,
    Indice,
    Periodo,
    StoricoCorto,
)
from spesometro_core.lista import NOMI_CATENA

from spesometro_web.salvataggio.vista_bozza import euro, numero, testo_data
from spesometro_web.stile.verdetto import Segno, percentuale

TITOLO = "I tuoi prezzi"
TESTO_VUOTO = "Ancora nessun acquisto: carica uno scontrino e da lì si comincia a contare."
TESTO_NON_DISPONIBILE = "I tuoi prezzi non si possono leggere ora: riprova tra poco."
TESTO_NESSUN_CONFRONTO = (
    "Nessun prodotto comprato in tutti e due i periodi, nella stessa catena e senza sconto."
)
TESTO_DA_CONTROLLARE = "Da controllare"
SPIEGAZIONE_DA_CONTROLLARE = (
    "Prezzo più che raddoppiato o sceso sotto la metà: di solito è un altro formato o un "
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

# Sotto, niente grafico: una barra tutta di un colore direbbe più di quello che si sa.
VOCI_MINIME_DEL_GRAFICO = 3

_GIORNI_IN_UN_MESE = Decimal("30.44")


def _arrotonda(valore: Decimal, passo: str) -> Decimal:
    return valore.quantize(Decimal(passo), rounding=ROUND_HALF_UP)


def _con_segno(valore: Decimal, testo: str) -> str:
    """`testo` (il valore assoluto) col segno davanti; zero senza segno."""
    if valore == 0:
        return testo
    return f"{'+' if valore > 0 else '−'}{testo}"


def testo_variazione(indice: Indice) -> str:
    """«+4,2%»; con confidenza bassa all'intero: «circa +4%»."""
    variazione = indice.paniere.variazione
    if indice.livello_confidenza is LivelloConfidenza.BASSA:
        return f"circa {percentuale(variazione)}"
    decimi = _arrotonda(variazione * 100, "0.1")
    return _con_segno(decimi, f"{numero(abs(decimi))}%") if decimi else "0%"


def testo_distanza(andamento: AndamentoPrezzi) -> str:
    """«in 5 mesi» tra gli inizi dei due periodi; «in un anno» solo nella stessa stagione."""
    if andamento.a_un_anno:
        return "in un anno"
    giorni = (andamento.adesso.dal - andamento.allora.dal).days
    return f"in {_arrotonda(giorni / _GIORNI_IN_UN_MESE, '1')} mesi"


def titolo_prezzi(andamento: AndamentoPrezzi) -> str:
    if andamento.indice is None:
        return TITOLO
    return f"{TITOLO}: {testo_variazione(andamento.indice)} {testo_distanza(andamento)}"


def testo_paniere(andamento: AndamentoPrezzi) -> str | None:
    """Le stesse cose in euro; `None` sotto le soglie."""
    if andamento.indice is None:
        return None
    return (
        "Le cose che si possono confrontare, nelle quantità di 8 settimane, costavano "
        f"{euro(andamento.indice.paniere.costo_allora)}. Ai prezzi di adesso: "
        f"{euro(andamento.indice.paniere.costo_adesso)}."
    )


def testo_senza_stagione(andamento: AndamentoPrezzi) -> str | None:
    if andamento.indice_senza_stagione is None:
        return None
    variazione = testo_variazione(andamento.indice_senza_stagione)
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
    """«1,09 → 1,15 €/pezzo», o «€/kg» per i prodotti a peso."""
    unita = "kg" if confronto.prodotto.a_peso else "pezzo"
    allora = numero(_arrotonda(confronto.prezzo_allora, "0.01"))
    adesso = euro(_arrotonda(confronto.prezzo_adesso, "0.01"))
    return f"{allora} → {adesso}/{unita}"


def testo_confronto(confronto: Confronto) -> str:
    """Dopo il nome del prodotto: «Lidl · 1,09 → 1,15 €/pezzo»."""
    return f"{NOMI_CATENA[confronto.catena]} · {testo_prezzi(confronto)}"


def testo_differenza(gruppo: GruppoConfrontato) -> str:
    """Quanto pesa sul conto: «+0,24 €»."""
    differenza = _arrotonda(gruppo.paniere.differenza, "0.01")
    return _con_segno(differenza, euro(abs(differenza)))


def segno_della_variazione(variazione: Decimal) -> Segno:
    """Lo stesso arrotondamento della percentuale accanto: mai «▲ 0%»."""
    testo = percentuale(variazione)
    if testo == "0%":
        return Segno.PARI
    return Segno.SU if variazione > 0 else Segno.GIU


def _per_segno(gruppi: Iterable[GruppoConfrontato]) -> dict[Segno, list[GruppoConfrontato]]:
    per_segno: dict[Segno, list[GruppoConfrontato]] = {
        Segno.SU: [],
        Segno.PARI: [],
        Segno.GIU: [],
    }
    for g in gruppi:
        per_segno[segno_della_variazione(g.paniere.variazione)].append(g)
    return per_segno


def sezioni(gruppi: Iterable[GruppoConfrontato]) -> list[tuple[str, list[GruppoConfrontato]]]:
    """I gruppi (già in ordine) in aumentati, calati (dal calo più forte) e uguali. Solo le
    sezioni con righe."""
    per_segno = _per_segno(gruppi)
    tutte = [
        (TESTO_AUMENTATI, per_segno[Segno.SU]),
        (TESTO_CALATI, per_segno[Segno.GIU][::-1]),
        (TESTO_UGUALI, per_segno[Segno.PARI]),
    ]
    return [(nome, della_sezione) for nome, della_sezione in tutte if della_sezione]


@dataclass(frozen=True, slots=True)
class ParteDelGrafico:
    segno: Segno
    voci: int
    testo: str  # «29 aumentate»


def parti_del_grafico(andamento: AndamentoPrezzi) -> list[ParteDelGrafico]:
    """Quante voci sono aumentate, uguali e calate, con gli stessi numeri del registro. Vuoto con
    troppe poche voci; una parte a zero non c'è."""
    if len(andamento.gruppi) < VOCI_MINIME_DEL_GRAFICO:
        return []
    parole = {
        Segno.SU: ("aumentata", "aumentate"),
        Segno.PARI: ("uguale", "uguali"),
        Segno.GIU: ("calata", "calate"),
    }
    per_segno = _per_segno(andamento.gruppi)
    return [
        ParteDelGrafico(segno, voci, f"{voci} {una if voci == 1 else tante}")
        for segno, (una, tante) in parole.items()
        if (voci := len(per_segno[segno]))
    ]


def descrizione_del_grafico(parti: Iterable[ParteDelGrafico]) -> str:
    """Il grafico in parole, per chi non lo vede."""
    elenco = list(parti)
    totale = sum(p.voci for p in elenco)
    return f"Su {totale} voci confrontate: {', '.join(p.testo for p in elenco)}"


def testo_del_grafico(andamento: AndamentoPrezzi) -> str:
    """Che cosa conta la barra; se le voci vanno al contrario della percentuale, anche perché."""
    testo = (
        f"{testo_voci(len(andamento.gruppi))} confrontate: ognuna conta uno, anche se pesa poco "
        "sulla spesa."
    )
    if andamento.indice is None:
        return testo
    per_segno = _per_segno(andamento.gruppi)
    in_piu = len(per_segno[Segno.SU]) - len(per_segno[Segno.GIU])
    variazione = andamento.indice.paniere.variazione
    if in_piu > 0 > variazione:
        return f"{testo} Le aumentate sono di più, ma le calate pesano di più."
    if in_piu < 0 < variazione:
        return f"{testo} Le calate sono di più, ma le aumentate pesano di più."
    return testo
