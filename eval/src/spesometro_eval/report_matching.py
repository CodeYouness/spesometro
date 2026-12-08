"""Report markdown del matching: una colonna per modello di testo (ADR 0021, SPEC §5).

Solo funzioni pure: golden set del matching e rigiochi già letti in, testo del report fuori. Il
rigioco e la lettura dei file sono del comando dell'eval (ticket 20).
"""

from collections.abc import Callable, Sequence
from decimal import Decimal

from spesometro_core.decisione_matching import Passo

from spesometro_eval.caricamento import GoldenMatching
from spesometro_eval.modelli import PredizioneMatching
from spesometro_eval.report import percentuale
from spesometro_eval.scorer_matching import (
    GRIGLIA_SOGLIE,
    PRECISION_SOGLIA_ALTA,
    QUOTA_SOGLIA_BASSA,
    MetricheMatching,
    PuntoNelTempo,
    nel_tempo,
    valuta_matching,
)

LIMITI_DEL_METODO = [
    "Deroga a «revisione umana sotto soglia» (ADR 0021): sotto la soglia bassa il modello crea "
    "prodotti e gruppi `auto`, rivisti dopo; il rigioco misura proprio quei prodotti.",
    "Deroga a «golden set annotato prima» (SPEC §5, ADR 0021): il golden set del matching è "
    "ridotto, precompilato da un modello, verificato a mano e annotato durante "
    "l'implementazione, con soglie provvisorie.",
    "Conad e Iper Lando sono entrambe catena `altra`: dizionari e alias «per catena» le "
    "mescolano, quindi un alias nato in una vale anche nell'altra.",
    "Le soglie proposte vengono da poche righe: sono un punto di partenza da rivedere quando "
    "il golden set cresce.",
]

_PASSI: list[tuple[str, Passo | None]] = [
    ("Risolte da regola («non prodotto»)", Passo.NON_PRODOTTO),
    ("Risolte da alias", Passo.ALIAS),
    ("Risolte da trigrammi", Passo.TRIGRAMMI),
    ("Risolte dal modello (tra i candidati)", Passo.MODELLO_CANDIDATI),
    ("Risolte dal modello (prodotto nuovo)", Passo.MODELLO_NUOVO),
    ("Rimaste da abbinare", None),
]


def _soglia(valore: Decimal | None) -> str:
    return "n/d" if valore is None else f"{valore:.2f}".replace(".", ",")


def _tabella(
    titolo: str,
    colonne: Sequence[str],
    righe: Sequence[tuple[str, Sequence[str]]],
) -> list[str]:
    return [
        f"| {titolo} | " + " | ".join(colonne) + " |",
        "|---|" + "---|" * len(colonne),
        *[f"| {nome} | " + " | ".join(celle) + " |" for nome, celle in righe],
    ]


def costruisci_report_matching(
    golden: GoldenMatching,
    predizioni: Sequence[PredizioneMatching],
    griglia: Sequence[Decimal] = GRIGLIA_SOGLIE,
) -> str:
    """Golden set del matching e un rigioco per modello di testo → report markdown.

    Le colonne seguono l'ordine di modello e versione del prompt.
    """
    ordinate = sorted(predizioni, key=lambda p: (p.modello, p.versione_prompt))
    metriche = [valuta_matching(golden, p, griglia) for p in ordinate]
    testata = golden.testata
    righe = [
        "# Report eval: matching",
        "",
        f"Golden set del matching: versione {testata.versione}, data {testata.data.isoformat()}.",
        f"Righe annotate: {golden.righe} in {len(golden.annotazioni)} scontrini. "
        f"Coppie «stesso gruppo sì/no»: {len(golden.coppie)}.",
    ]
    if testata.precompilato:
        righe.append(
            "Etichette precompilate da un modello e non ancora verificate a mano: "
            "i numeri sono provvisori."
        )
    if not ordinate:
        righe += ["", "Nessun rigioco del matching da valutare."]
    else:
        colonne = [f"`{p.modello}` ({p.versione_prompt})" for p in ordinate]
        righe += _criteri()
        righe += [
            "",
            "## Metriche",
            "",
            *_tabella("Metrica", colonne, _metriche(ordinate, metriche)),
        ]
        righe += _sezione_curva(colonne, metriche)
        righe += _sezione_soglia_bassa(colonne, metriche)
        righe += sezione_nel_tempo(golden, ordinate)
    righe += ["", "## Limiti del golden set e del metodo", ""]
    righe += [f"- {limite}" for limite in [*testata.limiti, *LIMITI_DEL_METODO]]
    return "\n".join(righe) + "\n"


def _criteri() -> list[str]:
    return [
        "",
        "Criteri (ADR 0021). **Misura a coppie**: due righe sono «lo stesso prodotto» "
        "nell'annotazione se hanno la stessa etichetta, nel rigioco se hanno lo stesso id; "
        "precision = coppie giuste su coppie del rigioco, recall = coppie giuste su coppie "
        "dell'annotazione; lo stesso per il gruppo. Etichette e id non si confrontano mai "
        "direttamente; le righe «non prodotto» non formano coppie. Una riga annotata senza "
        "voce nel rigioco conta come errore: non forma coppie e rende sbagliata ogni coppia "
        "«stesso gruppo sì/no» che la contiene.",
        "",
        "**Prodotto giusto di una riga**: quello che il rigioco ha dato alle righe precedenti "
        "con la stessa etichetta di prodotto; se non ce ne sono, il prodotto è nuovo e nessun "
        "candidato è giusto. Curva e soglie usano le righe non risolte per regola né per alias.",
    ]


def _metriche(
    predizioni: Sequence[PredizioneMatching], metriche: Sequence[MetricheMatching]
) -> list[tuple[str, list[str]]]:
    def per_modello(cella: Callable[[MetricheMatching], str]) -> list[str]:
        return [cella(m) for m in metriche]

    righe: list[tuple[str, list[str]]] = [
        ("Righe valutate", per_modello(lambda m: f"{m.valutate} su {m.annotate}")),
    ]
    for nome, attributo in (("prodotto", "prodotto"), ("gruppo", "gruppo")):
        righe += [
            (
                f"Precision {nome}",
                per_modello(lambda m, a=attributo: percentuale(getattr(m, a).precision)),
            ),
            (
                f"Recall {nome}",
                per_modello(lambda m, a=attributo: percentuale(getattr(m, a).recall)),
            ),
            (f"F1 {nome}", per_modello(lambda m, a=attributo: percentuale(getattr(m, a).f1))),
        ]
    righe.append(
        (
            "Accuracy sulle coppie «stesso gruppo»",
            per_modello(lambda m: percentuale(m.accuracy_coppie)),
        )
    )
    righe += [
        (nome, per_modello(lambda m, p=passo: percentuale(m.quota(p)))) for nome, passo in _PASSI
    ]
    righe.append(
        (
            "Risolte senza modello",
            per_modello(
                lambda m: percentuale(m.senza_modello / m.annotate if m.annotate else None)
            ),
        )
    )
    righe += [
        (
            "Soglie usate (alta / bassa)",
            [f"{_soglia(p.soglie.alta)} / {_soglia(p.soglie.bassa)}" for p in predizioni],
        ),
        ("Soglia alta proposta", per_modello(lambda m: _soglia(m.soglia_alta_proposta))),
        ("Soglia bassa proposta", per_modello(lambda m: _soglia(m.soglia_bassa_proposta))),
        (
            "Costo del rigioco (USD)",
            ["n/d" if p.costo_usd is None else str(p.costo_usd) for p in predizioni],
        ),
        (
            "Tempo del rigioco (s)",
            [
                "n/d" if p.tempo_s is None else f"{p.tempo_s:.1f}".replace(".", ",")
                for p in predizioni
            ],
        ),
    ]
    return righe


def _sezione_curva(colonne: Sequence[str], metriche: Sequence[MetricheMatching]) -> list[str]:
    soglie = [punto.soglia for punto in metriche[0].curva]
    righe = [
        (
            _soglia(soglia),
            [f"{percentuale(m.curva[i].precision)} ({m.curva[i].righe})" for m in metriche],
        )
        for i, soglia in enumerate(soglie)
    ]
    return [
        "",
        "## Curva precision–soglia",
        "",
        "Per ogni soglia: precision dell'abbinamento al primo candidato, sulle righe il cui primo "
        "candidato ha somiglianza almeno pari alla soglia (tra parentesi quante sono). Soglia alta "
        f"proposta: la più bassa con precision ≥ {_soglia(Decimal(str(PRECISION_SOGLIA_ALTA)))}.",
        "",
        *_tabella("Soglia", colonne, righe),
    ]


def _sezione_soglia_bassa(
    colonne: Sequence[str], metriche: Sequence[MetricheMatching]
) -> list[str]:
    soglie = [punto.soglia for punto in metriche[0].sotto_soglia]
    righe = [
        (
            _soglia(soglia),
            [
                f"{percentuale(m.sotto_soglia[i].quota)} "
                f"({m.sotto_soglia[i].trovabili} su {m.sotto_soglia[i].righe})"
                for m in metriche
            ],
        )
        for i, soglia in enumerate(soglie)
    ]
    return [
        "",
        "## Soglia bassa",
        "",
        "Per ogni soglia: tra le righe il cui primo candidato ha somiglianza sotto la soglia, "
        "quota di quelle con il prodotto giusto tra i primi 10 candidati (le righe di prodotti "
        "nuovi non sono mancati). Soglia bassa proposta: la più alta con quota sotto il "
        f"{percentuale(QUOTA_SOGLIA_BASSA)}.",
        "",
        *_tabella("Soglia", colonne, righe),
    ]


def sezione_nel_tempo(
    golden: GoldenMatching, predizioni: Sequence[PredizioneMatching]
) -> list[str]:
    """Una tabella: scontrini in ordine di data, per modello «senza modello / righe (giuste)»."""
    if not predizioni:
        return []
    per_modello = [{p.scontrino: p for p in nel_tempo(golden, pr)} for pr in predizioni]
    scontrini = list(dict.fromkeys(s for punti in per_modello for s in punti))

    def cella(punti: dict[str, PuntoNelTempo], scontrino: str) -> str:
        p = punti.get(scontrino)
        if p is None:
            return "—"
        giuste = f", giuste {p.giuste}" if p.senza_modello else ""
        return f"{p.senza_modello}/{p.righe} ({percentuale(p.quota)}{giuste})"

    colonne = [f"`{p.modello}` ({p.versione_prompt})" for p in predizioni]
    return [
        "",
        "## Matching nel tempo",
        "",
        "Scontrini nell'ordine del rigioco (per data): righe risolte senza modello (regola, "
        "alias, trigrammi) sulle righe annotate, e quante di quelle sono giuste. Se il matching "
        "impara, la quota sale scontrino dopo scontrino.",
        "",
        *_tabella(
            "Scontrino",
            colonne,
            [
                (f"{n}. `{s}`", [cella(punti, s) for punti in per_modello])
                for n, s in enumerate(scontrini, start=1)
            ],
        ),
    ]
