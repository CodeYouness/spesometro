"""Report delle ripetizioni: media e dispersione delle metriche su più giri per modello.

Un giro è una cartella `data/ripetizioni/giro-<n>/` con la stessa forma di `data/predizioni/`:
una sottocartella per modello, con le predizioni dell'estrazione (`*.json`) e, se c'è, il
rigioco del matching (`matching/rigioco.json`). Un singolo giro oscilla molto (lo stesso modello
ha dato risultati diversi tra due rigiochi del 5/12): il report riporta media, deviazione
standard campionaria, minimo e massimo, così il confronto tra modelli non dipende da un giro.

Solo funzioni pure su predizioni già lette, più `leggi_giri` che legge le cartelle.
"""

import statistics
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from spesometro_core.decisione_matching import Passo

from spesometro_eval.caricamento import GoldenMatching, GoldenSet, carica_predizioni
from spesometro_eval.modelli import PredizioneMatching, PredizionePagina, PredizioneScontrino
from spesometro_eval.rigioco_matching import file_del_rigioco, leggi_predizione
from spesometro_eval.scorer import valuta_scontrini, valuta_volantini
from spesometro_eval.scorer_matching import MetricheMatching, valuta_matching


@dataclass
class GiroModello:
    """Le predizioni di un modello in un giro."""

    giro: str
    scontrini: list[PredizioneScontrino] = field(default_factory=list)
    pagine: list[PredizionePagina] = field(default_factory=list)
    matching: PredizioneMatching | None = None


def leggi_giri(cartelle: Sequence[Path]) -> dict[str, list[GiroModello]]:
    """Modello → un `GiroModello` per giro in cui compare (cartelle in ordine di nome)."""
    per_modello: dict[str, list[GiroModello]] = defaultdict(list)
    for giro in sorted(cartelle):
        for cartella in sorted(p for p in giro.iterdir() if p.is_dir()):
            voce = GiroModello(giro=giro.name)
            predizioni = carica_predizioni(cartella)
            voce.scontrini = [p for _, p in predizioni.scontrini]
            voce.pagine = [p for _, p in predizioni.pagine]
            if file_del_rigioco(cartella).is_file():
                voce.matching = leggi_predizione(cartella)
            if voce.scontrini or voce.pagine or voce.matching:
                per_modello[cartella.name].append(voce)
    return dict(per_modello)


@dataclass(frozen=True)
class Serie:
    valori: list[float]

    def cella(
        self, formato: Callable[[float], str], nomi: tuple[str, str] = ("giro", "giri")
    ) -> str:
        """«media ± ds (min–max, n giri)»; `nomi` è la parola al singolare e al plurale."""
        if not self.valori:
            return "n/d"
        media = statistics.fmean(self.valori)
        if len(self.valori) == 1:
            return f"{formato(media)} (1 {nomi[0]})"
        ds = statistics.stdev(self.valori)
        return (
            f"{formato(media)} ± {formato(ds)} ({formato(min(self.valori))}–"
            f"{formato(max(self.valori))}, {len(self.valori)} {nomi[1]})"
        )


def _pct(valore: float) -> str:
    return f"{valore * 100:.1f}".replace(".", ",")


def _usd(valore: float) -> str:
    return f"{valore:.4f}".replace(".", ",")


def _secondi(valore: float) -> str:
    return f"{valore:.0f}"


def _serie[T](voci: Sequence[T], misura: Callable[[T], float | Decimal | None]) -> Serie:
    valori = [misura(v) for v in voci]
    return Serie([float(v) for v in valori if v is not None])


def _tabella(colonne: Sequence[str], righe: Sequence[tuple[str, Sequence[str]]]) -> list[str]:
    testo = [
        "| Metrica | " + " | ".join(f"`{c}`" for c in colonne) + " |",
        "|---|" + "---|" * len(colonne),
    ]
    testo += [f"| {nome} | " + " | ".join(celle) + " |" for nome, celle in righe]
    return testo


def _sezione_matching(
    golden: GoldenMatching, per_modello: dict[str, list[GiroModello]]
) -> list[str]:
    misurati: dict[str, list[tuple[PredizioneMatching, MetricheMatching]]] = {}
    for modello, giri in sorted(per_modello.items()):
        coppie = [(g.matching, valuta_matching(golden, g.matching)) for g in giri if g.matching]
        if coppie:
            misurati[modello] = coppie
    if not misurati:
        return ["", "## Matching", "", "Nessun rigioco del matching nei giri."]
    colonne = list(misurati)

    def riga(
        nome: str,
        misura: Callable[[tuple[PredizioneMatching, MetricheMatching]], float | Decimal | None],
        formato: Callable[[float], str] = _pct,
    ) -> tuple[str, list[str]]:
        return nome, [_serie(misurati[c], misura).cella(formato) for c in colonne]

    righe = [
        riga("F1 prodotto (%)", lambda pm: pm[1].prodotto.f1),
        riga("Precision prodotto (%)", lambda pm: pm[1].prodotto.precision),
        riga("Recall prodotto (%)", lambda pm: pm[1].prodotto.recall),
        riga("F1 gruppo (%)", lambda pm: pm[1].gruppo.f1),
        riga("Precision gruppo (%)", lambda pm: pm[1].gruppo.precision),
        riga("Recall gruppo (%)", lambda pm: pm[1].gruppo.recall),
        riga("Accuracy coppie «stesso gruppo» (%)", lambda pm: pm[1].accuracy_coppie),
        riga(
            "Risolte dal modello, tra i candidati (%)",
            lambda pm: pm[1].quota(Passo.MODELLO_CANDIDATI),
        ),
        riga(
            "Risolte dal modello, prodotto nuovo (%)", lambda pm: pm[1].quota(Passo.MODELLO_NUOVO)
        ),
        riga("Rimaste da abbinare (%)", lambda pm: pm[1].quota(None)),
        riga("Costo per rigioco (USD)", lambda pm: pm[0].costo_usd, _usd),
        riga("Tempo per rigioco (s)", lambda pm: pm[0].tempo_s, _secondi),
    ]
    return [
        "",
        "## Matching",
        "",
        "Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse "
        "metriche e criteri del report del matching (ADR 0021).",
        "",
        *_tabella(colonne, righe),
    ]


def _sezione_estrazione(golden: GoldenSet, per_modello: dict[str, list[GiroModello]]) -> list[str]:
    annotati_scontrini = {a.immagine: a.contenuto for _, a in golden.scontrini}
    annotate_pagine = {a.immagine: a.contenuto for _, a in golden.pagine}
    misure: dict[str, list[dict[str, float | None]]] = {}
    for modello, giri in sorted(per_modello.items()):
        valori = []
        for g in giri:
            if not g.scontrini and not g.pagine:
                continue
            voce: dict[str, float | None] = {}
            if g.scontrini:
                predetti = {p.immagine: p.contenuto for p in g.scontrini}
                m = valuta_scontrini([(a, predetti.get(i)) for i, a in annotati_scontrini.items()])
                acc = m.accuratezza
                for campo in ("totale", "data", "testo_grezzo", "prezzo"):
                    voce[campo] = acc.get(campo)
                voce["cifre_errate"] = m.cifre_errate
                voce["costo_scontrini"] = _somma_costi(g.scontrini)
            if g.pagine:
                predette = {p.immagine: p.contenuto for p in g.pagine}
                v = valuta_volantini(
                    [(i, a, predette.get(i)) for i, a in annotate_pagine.items()]
                ).totale
                voce["precision_gate"] = v.precision_gate
                voce["recall_gate"] = v.recall_gate
                voce["precision_severo"] = v.precision_severo
                voce["costo_pagine"] = _somma_costi(g.pagine)
            valori.append(voce)
        if valori:
            misure[modello] = valori
    if not misure:
        return ["", "## Estrazione", "", "Nessuna predizione dell'estrazione nei giri."]
    colonne = list(misure)

    def riga(
        nome: str, chiave: str, formato: Callable[[float], str] = _pct
    ) -> tuple[str, list[str]]:
        return nome, [_serie(misure[c], lambda v: v.get(chiave)).cella(formato) for c in colonne]

    righe = [
        riga("Scontrini: accuratezza `totale` (%)", "totale"),
        riga("Scontrini: accuratezza `data` (%)", "data"),
        riga("Scontrini: accuratezza `testo_grezzo` (%)", "testo_grezzo"),
        riga("Scontrini: accuratezza `prezzo` (%)", "prezzo"),
        riga("Scontrini: tasso di cifre errate (%)", "cifre_errate"),
        riga("Scontrini: costo per giro (USD)", "costo_scontrini", _usd),
        riga("Volantini: precision gate (%)", "precision_gate"),
        riga("Volantini: recall gate (%)", "recall_gate"),
        riga("Volantini: precision severo (%)", "precision_severo"),
        riga("Volantini: costo per giro (USD)", "costo_pagine", _usd),
    ]
    return [
        "",
        "## Estrazione",
        "",
        f"Scontrini annotati: {len(annotati_scontrini)}. Pagine annotate: {len(annotate_pagine)}. "
        "Stessi criteri del report dell'estrazione (ADR 0015); ogni cella come sopra.",
        "",
        *_tabella(colonne, righe),
    ]


def _somma_costi(
    predizioni: Sequence[PredizioneScontrino] | Sequence[PredizionePagina],
) -> float | None:
    costi = [p.costo_usd for p in predizioni if p.costo_usd is not None]
    return float(sum(costi, Decimal(0))) if costi else None


def costruisci_report_ripetizioni(
    golden: GoldenSet,
    matching: GoldenMatching | None,
    per_modello: dict[str, list[GiroModello]],
) -> str:
    righe = [
        "# Report eval: ripetizioni per modello",
        "",
        f"Golden set: versione {golden.testata.versione}, data {golden.testata.data.isoformat()}.",
        "Giri per modello: "
        + ", ".join(f"`{m}` {len(g)}" for m, g in sorted(per_modello.items()))
        + ".",
    ]
    if matching is not None:
        righe += _sezione_matching(matching, per_modello)
    righe += _sezione_estrazione(golden, per_modello)
    return "\n".join(righe) + "\n"
