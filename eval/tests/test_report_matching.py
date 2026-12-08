"""Report del matching: una colonna per modello di testo, curva, soglie proposte e limiti."""

from pathlib import Path
from typing import Any

from spesometro_core.decisione_matching import Passo
from spesometro_eval import modelli
from spesometro_eval.caricamento import GoldenMatching
from spesometro_eval.modelli import AnnotazioneMatching, CoppieMatching, PredizioneMatching
from spesometro_eval.report_matching import costruisci_report_matching

# Due scontrini: latte due volte, pane, un sacchetto; una coppia «stesso gruppo».
ETICHETTE = {
    "s1": [("latte", "latte"), ("pane", "pane"), None],
    "s2": [("latte", "latte"), ("pane-bio", "pane")],
}


def golden(limiti: list[str] | None = None) -> GoldenMatching:
    annotazioni = []
    for nome, righe in ETICHETTE.items():
        etichette = [
            {"riga": n, "testo_grezzo": f"RIGA {n}", "non_prodotto": True}
            if r is None
            else {"riga": n, "testo_grezzo": f"RIGA {n}", "prodotto": r[0], "gruppo": r[1]}
            for n, r in enumerate(righe, start=1)
        ]
        annotazioni.append(
            (Path(f"{nome}.json"), AnnotazioneMatching.model_validate({"righe": etichette}))
        )
    rif = {"scontrino": "s1", "riga": 2, "testo_grezzo": "RIGA 2"}
    coppie = [{"a": rif, "b": rif | {"scontrino": "s2"}, "stesso_gruppo": True}]
    testata = modelli.TestataMatching(
        versione="1", data="2026-12-02", precompilato=True, limiti=limiti or []
    )
    return GoldenMatching(
        testata, annotazioni, CoppieMatching.model_validate({"coppie": coppie}).coppie
    )


def voce(scontrino: str, n: int, prodotto: str | None, passo: Passo | None, **altro: Any) -> Any:
    gruppo = None if prodotto is None else f"g-{prodotto}"
    return (
        {"scontrino": scontrino, "riga": n, "passo": passo, "prodotto": prodotto}
        | {"gruppo": gruppo}
        | altro
    )


def predizione(modello: str, righe: list[Any], **dati: Any) -> PredizioneMatching:
    base = {
        "modello": modello,
        "versione_prompt": "matching-v1",
        "soglie": {"alta": "0.85", "bassa": "0.40"},
        "righe": righe,
    }
    return PredizioneMatching.model_validate(base | dati)


MISTRAL = predizione(
    "mistral-small-2603",
    [
        voce("s1", 1, "p1", Passo.MODELLO_NUOVO),
        voce("s1", 2, "p2", Passo.MODELLO_NUOVO),
        voce("s1", 3, None, Passo.NON_PRODOTTO),
        voce(
            "s2",
            1,
            "p1",
            Passo.TRIGRAMMI,
            candidati=[{"prodotto": "p1", "somiglianza": "0.9"}],
        ),
        voce("s2", 2, "p3", Passo.MODELLO_NUOVO),
    ],
    costo_usd="0.0123",
    tempo_s=12.5,
)
HAIKU = predizione(
    "claude-haiku-5-5",
    [voce("s1", 1, "q1", Passo.MODELLO_NUOVO), voce("s1", 2, "q2", Passo.MODELLO_NUOVO)],
    costo_usd="0.0456",
    tempo_s=7.3,
)


def test_il_report_cita_versione_e_data_del_golden_set_del_matching() -> None:
    report = costruisci_report_matching(golden(), [MISTRAL])

    assert "Golden set del matching: versione 1, data 2026-12-02." in report
    assert "precompilat" in report  # le etichette non sono ancora verificate a mano


def test_una_colonna_per_modello_con_costo_e_tempo() -> None:
    report = costruisci_report_matching(golden(), [MISTRAL, HAIKU])

    intestazione = next(r for r in report.splitlines() if r.startswith("| Metrica"))
    assert "`claude-haiku-5-5` (matching-v1)" in intestazione
    assert "`mistral-small-2603` (matching-v1)" in intestazione
    assert intestazione.index("claude-haiku") < intestazione.index("mistral")
    assert _riga(report, "Costo del rigioco (USD)") == ["0.0456", "0.0123"]
    assert _riga(report, "Tempo del rigioco (s)") == ["7,3", "12,5"]


def test_metriche_valutate_n_su_m_e_quote_per_passo() -> None:
    report = costruisci_report_matching(golden(), [MISTRAL, HAIKU])

    assert _riga(report, "Righe valutate") == ["2 su 5", "5 su 5"]
    # Haiku: due righe, nessuna coppia nel rigioco. Mistral: prodotti giusti, ma pane-bio
    # finisce in un gruppo a sé invece che con pane.
    assert _riga(report, "F1 prodotto") == ["0,0%", "100,0%"]
    assert _riga(report, "Precision gruppo") == ["n/d", "100,0%"]
    assert _riga(report, "Recall gruppo") == ["0,0%", "50,0%"]
    assert _riga(report, "Accuracy sulle coppie «stesso gruppo»") == ["0,0%", "0,0%"]
    assert _riga(report, "Risolte da regola («non prodotto»)") == ["0,0%", "20,0%"]
    assert _riga(report, "Risolte da trigrammi") == ["0,0%", "20,0%"]
    assert _riga(report, "Risolte dal modello (prodotto nuovo)") == ["40,0%", "60,0%"]
    assert _riga(report, "Risolte senza modello") == ["0,0%", "40,0%"]
    assert _riga(report, "Soglie usate (alta / bassa)") == ["0,85 / 0,40", "0,85 / 0,40"]


def test_curva_e_soglie_proposte() -> None:
    report = costruisci_report_matching(golden(), [MISTRAL])

    assert "## Curva precision–soglia" in report
    # Una sola riga ai trigrammi (0,9, giusta) per Mistral; s2 riga 2 è pane-bio, nuovo.
    assert _riga(report, "0,90") == ["100,0% (1)"]
    assert _riga(report, "0,95") == ["n/d (0)"]
    assert _riga(report, "Soglia alta proposta") == ["0,05"]
    assert "## Soglia bassa" in report
    assert "Soglia bassa proposta" in report


def test_sezione_dei_limiti() -> None:
    report = costruisci_report_matching(golden(["Golden set ridotto: 78 righe."]), [MISTRAL])

    limiti = report.split("## Limiti", 1)[1]
    assert "- Golden set ridotto: 78 righe." in limiti
    assert "revisione umana sotto soglia" in limiti
    assert "annotato prima" in limiti
    assert "Conad" in limiti and "Iper Lando" in limiti


def test_senza_predizioni_il_report_lo_dice() -> None:
    report = costruisci_report_matching(golden(), [])

    assert "Nessun rigioco del matching" in report


def _riga(report: str, metrica: str) -> list[str]:
    """Le celle dei modelli nella riga di tabella che inizia con `metrica`."""
    for r in report.splitlines():
        celle = [c.strip() for c in r.strip("|").split("|")]
        if r.startswith("|") and celle[0] == metrica:
            return celle[1:]
    raise AssertionError(f"riga '{metrica}' assente dal report:\n{report}")


def test_sezione_del_matching_nel_tempo() -> None:
    report = costruisci_report_matching(golden(), [MISTRAL, HAIKU])

    assert "## Matching nel tempo" in report
    sezione = report.split("## Matching nel tempo")[1].split("## Limiti")[0]
    assert sezione.count("| 1. `") == 1 and "| 2. `" in sezione
