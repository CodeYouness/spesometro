"""Report markdown: versione e data del golden set, metriche, costo e tempo se presenti."""

from collections import Counter, defaultdict
from decimal import Decimal

from spesometro_core.estrazione_pagina_volantino import MotivoScarto
from spesometro_core.provider.anthropic_provider import MODELLO_ANTHROPIC

from spesometro_eval.caricamento import GoldenSet, Predizioni
from spesometro_eval.intervalli import wilson
from spesometro_eval.modelli import (
    AnnotazionePagina,
    AnnotazioneScontrino,
    PredizionePagina,
    PredizioneScontrino,
)
from spesometro_eval.scorer import (
    SOGLIA_GATE_PRECISION,
    SOGLIA_SOMIGLIANZA,
    ConteggiOfferte,
    MetricheScontrini,
    intervallo_per_scontrino,
    valuta_scontrini,
    valuta_volantini,
)

# Il gate di S1 si dichiara solo sul modello di default (SPEC §3.2): gli altri modelli sono
# confronti e dicono solo se la soglia è raggiunta.
MODELLO_DEL_GATE = MODELLO_ANTHROPIC

REGOLA_SENZA_PREDIZIONE = (
    "Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi "
    "numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate."
)


def percentuale(valore: float | None) -> str:
    if valore is None:
        return "n/d"
    return f"{valore * 100:.1f}%".replace(".", ",")


def intervallo(estremi: tuple[float, float] | None) -> str:
    """«92,9–100,0%», o «n/d»."""
    if estremi is None:
        return "n/d"
    basso, alto = estremi
    return f"{percentuale(basso).removesuffix('%')}–{percentuale(alto)}"


def _numero(valore: float) -> str:
    return f"{valore:g}".replace(".", ",")


def costruisci_report(
    golden: GoldenSet,
    predizioni: Predizioni,
    avvisi: list[str],
    soglia: float = SOGLIA_SOMIGLIANZA,
) -> str:
    scontrini = {a.immagine: a for _, a in golden.scontrini}
    pagine = {a.immagine: a for _, a in golden.pagine}
    per_gruppo_scontrini: dict[tuple[str, str], list[PredizioneScontrino]] = defaultdict(list)
    for _, predizione in predizioni.scontrini:
        if predizione.immagine in scontrini:
            per_gruppo_scontrini[(predizione.modello, predizione.versione_prompt)].append(
                predizione
            )
    per_gruppo_pagine: dict[tuple[str, str], list[PredizionePagina]] = defaultdict(list)
    for _, predizione_pagina in predizioni.pagine:
        if predizione_pagina.immagine in pagine:
            per_gruppo_pagine[
                (predizione_pagina.modello, predizione_pagina.versione_prompt)
            ].append(predizione_pagina)

    righe = [
        "# Report eval: scontrini e volantini",
        "",
        f"Golden set: versione {golden.testata.versione}, data {golden.testata.data.isoformat()}.",
        f"Scontrini annotati: {len(scontrini)}. Pagine di volantino annotate: {len(pagine)}.",
    ]
    if golden.testata.limiti:
        righe += [
            "",
            "## Limiti del golden set",
            "",
            *[f"- {limite}" for limite in golden.testata.limiti],
        ]
    for gruppo in sorted(per_gruppo_scontrini.keys() | per_gruppo_pagine.keys()):
        modello, prompt = gruppo
        righe += ["", f"## {modello} (prompt {prompt})"]
        if gruppo in per_gruppo_scontrini:
            righe += _sezione_scontrini(per_gruppo_scontrini[gruppo], scontrini)
        if gruppo in per_gruppo_pagine:
            righe += _sezione_volantini(per_gruppo_pagine[gruppo], pagine, soglia, modello)
    if not per_gruppo_scontrini and not per_gruppo_pagine:
        righe += ["", "Nessuna predizione corrispondente a un'annotazione."]
    if avvisi:
        righe += ["", "## Avvisi", "", *[f"- {a}" for a in avvisi]]
    return "\n".join(righe) + "\n"


def _costo_e_tempo(gruppo: list[PredizioneScontrino] | list[PredizionePagina]) -> list[str]:
    righe = []
    costi = [p.costo_usd for p in gruppo if p.costo_usd is not None]
    if costi:
        totale = sum(costi, Decimal(0))
        righe.append(f"| Costo totale (USD) | {totale} |")
        righe.append(f"| Costo medio per elemento (USD) | {totale / len(costi):.6f} |")
    tempi = [p.tempo_s for p in gruppo if p.tempo_s is not None]
    if tempi:
        righe.append(f"| Tempo medio per elemento (s) | {sum(tempi) / len(tempi):.1f} |")
    return righe


def _sezione_scontrini(
    gruppo: list[PredizioneScontrino], annotati: dict[str, AnnotazioneScontrino]
) -> list[str]:
    predetti = {p.immagine: p.contenuto for p in gruppo}
    coppie = [(a.contenuto, predetti.get(immagine)) for immagine, a in annotati.items()]
    metriche: MetricheScontrini = valuta_scontrini(coppie)
    righe = [
        "",
        "### Scontrini",
        "",
        f"Scontrini valutati: {len(predetti)} su {len(annotati)}.",
        REGOLA_SENZA_PREDIZIONE,
        "",
        "Criteri: un valore conta se è identico all'annotazione. Le righe si allineano per "
        "sequenza sul testo normalizzato (maiuscole, spazi e punteggiatura non contano), ma "
        "`testo_grezzo` si confronta carattere per carattere: un refuso nel testo di una riga "
        "la fa contare come mancante più inventata.",
        "",
        "Il tasso di cifre errate mescola due cause, qui anche separate: cifre sbagliate sulle "
        "righe allineate (errore di lettura dei numeri) e righe non allineate (mancanti o "
        "inventate, spesso per un testo diverso dall'annotazione). Intervalli al 95% bootstrap "
        "per scontrino (2000 ricampionamenti, seme fisso): le righe dello stesso scontrino non "
        "sono indipendenti.",
        "",
        "| Metrica | Valore | IC 95% (bootstrap per scontrino) |",
        "|---|---|---|",
    ]
    righe += [
        f"| Accuratezza `{c}` | {percentuale(v)} |  |" for c, v in metriche.accuratezza.items()
    ]
    for nome, misura in (
        ("Tasso di cifre errate", lambda m: m.cifre_errate),
        ("Cifre errate sulle righe allineate", lambda m: m.cifre_errate_allineate),
        ("Righe annotate non allineate (mancanti)", lambda m: m.righe_mancanti),
        ("Righe predette non allineate (inventate)", lambda m: m.righe_inventate),
    ):
        righe.append(
            f"| {nome} | {percentuale(misura(metriche))} "
            f"| {intervallo(intervallo_per_scontrino(coppie, misura))} |"
        )
    righe.append(
        f"| Righe allineate | {metriche.righe_allineate} su {metriche.righe_annotate} annotate "
        f"e {metriche.righe_predette} predette |  |"
    )
    return righe + [f"{r}  |" for r in _costo_e_tempo(gruppo)]


def _riga_offerte(nome: str, conteggi: ConteggiOfferte, costo_e_tempo: str = "|  |  |") -> str:
    return (
        f"| {nome} | {conteggi.estratte} | {conteggi.annotate} "
        f"| {percentuale(conteggi.precision_gate)} | {percentuale(conteggi.recall_gate)} "
        f"| {percentuale(conteggi.precision_severo)} | {percentuale(conteggi.recall_severo)} "
        f"{costo_e_tempo}"
    )


def _costo_e_tempo_pagina(predizione: PredizionePagina | None) -> str:
    costo = "n/d" if predizione is None or predizione.costo_usd is None else predizione.costo_usd
    tempo = (
        "n/d" if predizione is None or predizione.tempo_s is None else f"{predizione.tempo_s:.1f}"
    )
    return f"| {costo} | {tempo} |"


def _esito_gate(modello: str, esito: bool | None) -> str:
    if modello == MODELLO_DEL_GATE:
        parole = {None: "n/d", True: "superato", False: "non superato"}[esito]
        return f"Gate di S1 (precision gate ≥ {_numero(SOGLIA_GATE_PRECISION * 100)}%): {parole}."
    parole = {None: "n/d", True: "raggiunta", False: "non raggiunta"}[esito]
    return (
        f"Soglia di precision gate (≥ {_numero(SOGLIA_GATE_PRECISION * 100)}%): {parole}. "
        f"Non è un gate: il gate di S1 si dichiara su `{MODELLO_DEL_GATE}`."
    )


def _sezione_volantini(
    gruppo: list[PredizionePagina],
    annotate: dict[str, AnnotazionePagina],
    soglia: float,
    modello: str,
) -> list[str]:
    predette = {p.immagine: p.contenuto for p in gruppo}
    metriche = valuta_volantini(
        [(immagine, a.contenuto, predette.get(immagine)) for immagine, a in annotate.items()],
        soglia,
    )
    righe = [
        "",
        "### Offerte dei volantini",
        "",
        f"Pagine valutate: {len(predette)} su {len(annotate)}.",
        REGOLA_SENZA_PREDIZIONE,
        "",
        "Criteri (ADR 0015). **Gate**: nella stessa pagina, un'offerta estratta è corretta se si "
        "accoppia uno a uno con un'annotata per `prezzo_confezione` identico al centesimo e "
        f"nome normalizzato simile (soglia di somiglianza {_numero(soglia)}). "
        "**Severo**, solo informativo: un accoppiamento uno a uno massimo, calcolato a parte, "
        "sulle sole coppie del gate con tutti i campi uguali; confronta anche `testo_grezzo` "
        "carattere per carattere.",
        "",
        _esito_gate(modello, metriche.totale.esito_gate),
        "",
        "| Livello | Estratte | Annotate | Precision (gate) | Recall (gate) "
        "| Precision (severo) | Recall (severo) | Costo (USD) | Tempo (s) |",
        "|---|---|---|---|---|---|---|---|---|",
        _riga_offerte("Totale", metriche.totale),
    ]
    intervalli_totale = _wilson_totale(metriche.totale)
    righe += [_riga_offerte(nome, c) for nome, c in metriche.per_volantino]
    per_immagine = {p.immagine: p for p in gruppo}
    righe += [
        _riga_offerte(nome, c, _costo_e_tempo_pagina(per_immagine.get(nome)))
        for nome, c in metriche.per_pagina
    ]
    righe += ["", intervalli_totale]
    costo_e_tempo = _costo_e_tempo(gruppo)
    if costo_e_tempo:
        righe += ["", "| Metrica | Valore |", "|---|---|", *costo_e_tempo]
    return righe + _scartate(gruppo)


def _wilson_totale(c: ConteggiOfferte) -> str:
    return (
        "Intervalli di Wilson al 95% sul totale: precision gate "
        f"{intervallo(wilson(c.corrette_gate, c.estratte))}, recall gate "
        f"{intervallo(wilson(c.corrette_gate, c.annotate))}; precision severa "
        f"{intervallo(wilson(c.corrette_severo, c.estratte))}. Le offerte della stessa pagina "
        "non sono indipendenti: l'intervallo vero è più largo."
    )


def _scartate(gruppo: list[PredizionePagina]) -> list[str]:
    """Totale delle offerte scartate in estrazione (ADR 0018), per motivo."""
    totali: Counter[MotivoScarto] = Counter()
    for predizione in gruppo:
        totali.update(predizione.scartate_per_motivo)
    dettaglio = ", ".join(f"{motivo.value}: {n}" for motivo, n in sorted(totali.items()))
    return ["", f"Offerte scartate: {totali.total()}" + (f" ({dettaglio})" if dettaglio else "")]
