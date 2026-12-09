"""Report markdown del simulatore: magazzino, verdetto e carrello contro la verità (ADR 0033)."""

from collections.abc import Callable, Sequence
from decimal import Decimal

from spesometro_eval.corsa_simulatore import PredizioneSimulatore
from spesometro_eval.ripetizioni import Serie
from spesometro_eval.scorer_simulatore import (
    GIORNI_DI_MARGINE,
    MetricheCarrello,
    MetricheMagazzino,
    MetricheVerdetto,
    metriche_carrello,
    metriche_magazzino,
    metriche_verdetto,
)
from spesometro_eval.simulatore import SOGLIA_CONVIENE, famiglie

VERDETTI_DA_CONTROLLARE = 20


def _pct(valore: float | None) -> str:
    return "n/d" if valore is None else f"{valore * 100:.1f}".replace(".", ",") + "%"


def _euro(valore: Decimal | None) -> str:
    if valore is None:
        return "n/d"
    return f"{valore:.2f}".replace(".", ",") + " €"


def _scarto(valore: Decimal | None) -> str:
    return "—" if valore is None else f"{valore * 100:+.0f}%"


def _cella(testo: str) -> str:
    return " ".join(testo.split()).replace("|", "\\|")


def valuta(
    predizione: PredizioneSimulatore,
) -> tuple[list[MetricheMagazzino], MetricheVerdetto, list[MetricheCarrello]]:
    """Rigenera le famiglie (con la verità) da seme e giorno della corsa e le confronta con gli
    esiti letti dal database."""
    fam = famiglie(predizione.seme, predizione.famiglie, predizione.oggi)
    esiti = sorted(predizione.esiti, key=lambda e: e.indice)
    return (
        metriche_magazzino(fam, esiti),
        metriche_verdetto(fam, esiti),
        metriche_carrello(fam, esiti),
    )


def sezione_magazzino(righe: Sequence[MetricheMagazzino]) -> list[str]:
    testo = [
        "## Magazzino: «finito sì/no»",
        "",
        "Gruppi comprati dalle famiglie, stato del magazzino il giorno della corsa contro la "
        "scorta vera (finito = scorta vera a zero). «Non stimabili»: «consumo non ancora "
        "stimabile» (non deperibili al livello 0), fuori da accuratezza, precision e recall.",
        "",
        "Baseline «mai finito»: un magazzino che dice sempre «in casa», sugli stessi gruppi "
        "stimabili. «Entro ±3 giorni»: fini stimate (livelli ≥ 1) a non più di "
        f"{GIORNI_DI_MARGINE} giorni dalla fine vera.",
        "",
        "| Livello | Gruppi | Non stimabili | Accuratezza | Baseline «mai finito» | "
        "Precision «finito» | Recall «finito» | Errore medio sulla fine (giorni) | "
        "Fine entro ±3 giorni |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m in righe:
        errore = m.errore_medio_giorni
        testo.append(
            f"| {m.livello} | {m.gruppi} | {m.non_stimabili} | {_pct(m.accuratezza)} | "
            f"{_pct(m.accuratezza_mai_finito)} | {_pct(m.precision)} | {_pct(m.recall)} | "
            f"{'n/d' if errore is None else f'{errore:.1f}'.replace('.', ',')} | "
            f"{_pct(m.fine_entro_3_giorni)} |"
        )
    return testo


def _giusto(valore: bool | None) -> str:
    return "" if valore is None else "sì" if valore else "NO"


def sezione_verdetto(m: MetricheVerdetto) -> list[str]:
    soglia = f"{SOGLIA_CONVIENE * 100:.0f}%"
    testo = [
        "## Verdetto sulle offerte",
        "",
        f"Offerte valide sui gruppi comprati: {m.offerte}. Con prezzo di riferimento (etichetta "
        f"con un confronto): **{m.con_riferimento}** ({_pct(m.quota_con_riferimento)}).",
        "",
        f"«Conviene davvero»: scarto vero ≤ {soglia} sul prezzo che la famiglia paga di solito "
        "(scaffale della catena dove compra il gruppo). Precision sulle «conviene», recall su "
        "tutte le offerte che convengono davvero (anche quelle senza riferimento):",
        "",
        f"- Precision di «conviene»: **{_pct(m.precision)}** "
        f"({m.veri_positivi} giuste su {m.veri_positivi + m.falsi_positivi})",
        f"- Recall di «conviene»: **{_pct(m.recall)}** "
        f"({m.veri_positivi} trovate su {m.veri_positivi + m.falsi_negativi})",
        "",
        "| Etichetta | Offerte | Conviene davvero | Non conviene davvero |",
        "|---|---|---|---|",
    ]
    for etichetta, n in m.per_etichetta.items():
        si = m.matrice.get((etichetta, True), 0)
        testo.append(f"| {etichetta} | {n} | {si} | {n - si} |")
    testo += [
        "",
        f"### {VERDETTI_DA_CONTROLLARE} verdetti da controllare a mano",
        "",
        "Le offerte della prima famiglia (SPEC §5: «controllo a mano di 20 verdetti»). Prezzo "
        "per unità base del gruppo; «Giusto» vuoto senza un confronto.",
        "",
        "| Famiglia | Offerta | Catena | Prezzo | Riferimento | Etichetta | Scarto app | "
        "Scarto vero | Giusto |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    prima = min((g.famiglia for g in m.giudicati), default=None)
    da_mostrare = [g for g in m.giudicati if g.famiglia == prima][:VERDETTI_DA_CONTROLLARE]
    for g in da_mostrare:
        testo.append(
            f"| {g.famiglia} | {_cella(g.testo)} | {g.catena} | {_euro(g.prezzo_unitario)} | "
            f"{_euro(g.riferimento)} | {g.etichetta} | {_scarto(g.scarto_app)} | "
            f"{_scarto(g.scarto_vero)} | {_giusto(g.giusto)} |"
        )
    return testo


def sezione_carrello(righe: Sequence[MetricheCarrello]) -> list[str]:
    testo = [
        "## Carrello: risparmio della lista ottimizzata",
        "",
        "Per ogni famiglia la lista proposta dall'app (stesse funzioni del grafo, senza "
        "approvazione), costata ai prezzi veri di oggi: catena scelta riga per riga (offerta "
        "compresa se usabile) contro tutta la lista nell'abituale vera della famiglia, con la "
        "scorta extra a prezzo pieno (senza l'app la si comprerebbe più avanti, senza offerta). "
        "2 negozi al massimo.",
        "",
        "| Soglia di viaggio | Famiglie | Spesa tutta nell'abituale | Risparmio vero | "
        "Risparmio vero (%) | Risparmio dichiarato | Con un secondo negozio | "
        "Proposta più cara |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in righe:
        testo.append(
            f"| {_euro(m.soglia)} | {len(m.famiglie)} | {_euro(m.costo_abituale)} | "
            f"**{_euro(m.risparmio_vero)}** | {_pct(m.quota_risparmiata)} | "
            f"{_euro(m.risparmio_dichiarato)} | {m.con_altro_negozio} | {m.peggiori} |"
        )
    if righe:
        sbagliate = sum(not c.abituale_giusta for c in righe[0].famiglie)
        testo += ["", f"Abituale dedotta diversa da quella vera: {sbagliate} famiglie."]
    return testo


def _cifra(valore: float) -> str:
    return f"{valore * 100:.1f}".replace(".", ",")


def _euro_cifra(valore: float) -> str:
    return f"{valore:.2f}".replace(".", ",")


def _giorni(valore: float) -> str:
    return f"{valore:.1f}".replace(".", ",")


def _metriche_del_seme(predizione: PredizioneSimulatore) -> dict[str, float | Decimal | None]:
    """Le metriche principali di un seme, per nome della riga in `sezione_semi`."""
    magazzino, verdetto, carrello = valuta(predizione)
    tutti = next(m for m in magazzino if m.livello == "tutti")
    per_soglia = {int(c.soglia): c for c in carrello}
    valori: dict[str, float | Decimal | None] = {
        "Magazzino: accuratezza «finito sì/no» (%)": tutti.accuratezza,
        "Magazzino: baseline «mai finito» (%)": tutti.accuratezza_mai_finito,
        "Magazzino: precision «finito» (%)": tutti.precision,
        "Magazzino: recall «finito» (%)": tutti.recall,
        "Magazzino: errore medio sulla fine (giorni)": tutti.errore_medio_giorni,
        "Magazzino: fine stimata entro ±3 giorni (%)": tutti.fine_entro_3_giorni,
        "Verdetto: offerte con riferimento (%)": verdetto.quota_con_riferimento,
        "Verdetto: precision «conviene» (%)": verdetto.precision,
        "Verdetto: recall «conviene» (%)": verdetto.recall,
    }
    for soglia in (5, 0):
        c = per_soglia.get(soglia)
        valori[f"Carrello: risparmio vero a soglia {soglia} € (%)"] = (
            None if c is None else c.quota_risparmiata
        )
        valori[f"Carrello: risparmio vero a soglia {soglia} € (€)"] = (
            None if c is None else c.risparmio_vero
        )
    return valori


def _formato_semi(nome: str) -> Callable[[float], str]:
    if nome.endswith("(giorni)"):
        return lambda v: f"{v:.1f}".replace(".", ",")
    if nome.endswith("(€)"):
        return lambda v: f"{v:.2f}".replace(".", ",")
    return lambda v: f"{v * 100:.1f}".replace(".", ",")


def sezione_semi(predizioni: Sequence[PredizioneSimulatore]) -> list[str]:
    """Le metriche principali su più semi (rifiniture 13): media ± deviazione standard
    campionaria (minimo–massimo, semi). Un seme è un campione di famiglie: la deviazione dice
    quanto il numero di un seme solo dipende dalle famiglie estratte."""
    ordinate = sorted(predizioni, key=lambda p: p.seme)
    per_seme = [_metriche_del_seme(p) for p in ordinate]
    famiglie_per_seme = ", ".join(str(n) for n in sorted({p.famiglie for p in ordinate}))
    semi = [p.seme for p in ordinate]
    consecutivi = semi == list(range(semi[0], semi[-1] + 1))
    elenco = f"{semi[0]}–{semi[-1]}" if consecutivi else ", ".join(map(str, semi))
    testo = [
        "## Simulatore su più semi",
        "",
        f"{len(ordinate)} semi ({elenco}), {famiglie_per_seme} "
        f"famiglie per seme, giorno della corsa {ordinate[0].oggi.isoformat()}. Ogni cella: "
        "media ± deviazione standard campionaria (minimo–massimo, semi).",
        "",
        "| Metrica | Valore |",
        "|---|---|",
    ]
    for nome in per_seme[0]:
        serie = Serie([float(v) for m in per_seme if (v := m[nome]) is not None])
        testo.append(f"| {nome} | {serie.cella(_formato_semi(nome), ('seme', 'semi'))} |")
    return testo


LIMITI = [
    "## Limiti",
    "",
    "- Nessuna offerta multi-acquisto: le offerte sono a prezzo semplice, una su dieci con la "
    "carta fedeltà (usabile solo nell'abituale, l'unica carta della famiglia).",
    "- Dati sintetici: consumo, prezzi e offerte vengono da un generatore con regole scelte da "
    "noi (`spesometro_eval.simulatore`), non da famiglie vere. Misurano le regole dell'app su "
    "abitudini plausibili, non l'app sul mondo.",
    "- Nessun feedback dell'utente («È finito», «Ne ho ancora») e nessuna scadenza a mano: il "
    "livello 2 viene solo da 4 o più acquisti.",
    "- Il «prezzo vero» delle offerte è quello del volantino: nessun errore di estrazione né di "
    "abbinamento (le offerte sono abbinate al gruppo giusto, come le rivedrebbe l'utente).",
    "- Il tasso di accettazione delle righe della lista (SPEC §5) non si misura: serve un "
    "utente vero.",
]


def costruisci_report_simulatore(predizione: PredizioneSimulatore) -> str:
    magazzino, verdetto, carrello = valuta(predizione)
    testo = [
        "# Report eval: simulatore di famiglie",
        "",
        f"{predizione.famiglie} famiglie simulate, seme {predizione.seme}, giorno della corsa "
        f"{predizione.oggi.isoformat()} (ADR 0033). Scritte su un Postgres usa e getta e lette "
        "con le funzioni della produzione; nessun modello, costo zero.",
        "",
        *sezione_magazzino(magazzino),
        "",
        *sezione_verdetto(verdetto),
        "",
        *sezione_carrello(carrello),
        "",
        *LIMITI,
    ]
    return "\n".join(testo) + "\n"
