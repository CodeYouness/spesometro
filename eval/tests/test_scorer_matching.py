"""Metriche del matching: misura a coppie, coppie «stesso gruppo», curva e soglie proposte."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from spesometro_core.decisione_matching import Passo
from spesometro_eval import modelli
from spesometro_eval.caricamento import GoldenMatching
from spesometro_eval.modelli import AnnotazioneMatching, CoppieMatching, PredizioneMatching
from spesometro_eval.scorer_matching import nel_tempo, valuta_matching

NP = "non-prodotto"
"""Segnaposto di `golden`: la riga è annotata «non prodotto»."""


def golden(scontrini: dict[str, list[str | tuple[str, str]]], coppie: Any = ()) -> GoldenMatching:
    """Scontrini → righe annotate: `(prodotto, gruppo)` oppure `NP`."""
    annotazioni = []
    for nome, righe in scontrini.items():
        etichette = [
            {"riga": n, "testo_grezzo": f"RIGA {n}", "non_prodotto": True}
            if r == NP
            else {"riga": n, "testo_grezzo": f"RIGA {n}", "prodotto": r[0], "gruppo": r[1]}
            for n, r in enumerate(righe, start=1)
        ]
        annotazioni.append(
            (Path(f"{nome}.json"), AnnotazioneMatching.model_validate({"righe": etichette}))
        )
    testata = modelli.TestataMatching(versione="1", data="2026-12-02", precompilato=True)
    return GoldenMatching(
        testata, annotazioni, CoppieMatching.model_validate({"coppie": coppie}).coppie
    )


def riga(
    scontrino: str,
    n: int,
    prodotto: str | None,
    gruppo: str | None = None,
    passo: Passo | None = None,
    candidati: Any = (),
) -> dict[str, Any]:
    if passo is None and prodotto is not None:
        passo = Passo.MODELLO_NUOVO
    return {
        "scontrino": scontrino,
        "riga": n,
        "passo": passo,
        "prodotto": prodotto,
        "gruppo": gruppo if gruppo is not None or prodotto is None else f"g-{prodotto}",
        "candidati": [{"prodotto": p, "somiglianza": s} for p, s in candidati],
    }


def predizione(righe: list[dict[str, Any]], **dati: Any) -> PredizioneMatching:
    base = {
        "modello": "mistral-small-2603",
        "versione_prompt": "matching-v1",
        "soglie": {"alta": "0.85", "bassa": "0.40"},
        "righe": righe,
    }
    return PredizioneMatching.model_validate(base | dati)


def test_tutto_giusto_precision_recall_e_f1_valgono_uno() -> None:
    g = golden(
        {"s1": [("latte", "latte"), ("latte", "latte"), ("pane", "pane"), ("pane-bio", "pane")]}
    )
    p = predizione(
        [
            riga("s1", 1, "p1", "g1"),
            riga("s1", 2, "p1", "g1", Passo.ALIAS),
            riga("s1", 3, "p2", "g2"),
            riga("s1", 4, "p3", "g2"),
        ]
    )

    m = valuta_matching(g, p)

    for misura in (m.prodotto, m.gruppo):
        assert misura.precision == 1.0
        assert misura.recall == 1.0
        assert misura.f1 == 1.0


def test_un_gruppo_spezzato_in_due_lascia_la_precision_e_abbassa_la_recall() -> None:
    g = golden({"s1": [("latte-1l", "latte"), ("latte-1l", "latte"), ("latte-500", "latte")]})
    # Prodotti giusti; il terzo finisce in un gruppo a sé.
    p = predizione(
        [riga("s1", 1, "p1", "g1"), riga("s1", 2, "p1", "g1"), riga("s1", 3, "p2", "g2")]
    )

    m = valuta_matching(g, p)

    assert m.gruppo.precision == 1.0
    assert m.gruppo.recall == pytest.approx(1 / 3)  # 1 coppia su 3 attese
    assert m.gruppo.f1 == pytest.approx(0.5)
    assert m.prodotto.f1 == 1.0


def test_due_prodotti_fusi_in_uno_lasciano_la_recall_e_abbassano_la_precision() -> None:
    g = golden({"s1": [("pane", "pane"), ("pane", "pane"), ("pane-bio", "pane")]})
    p = predizione(
        [riga("s1", 1, "p1", "g1"), riga("s1", 2, "p1", "g1"), riga("s1", 3, "p1", "g1")]
    )

    m = valuta_matching(g, p)

    assert m.prodotto.recall == 1.0
    assert m.prodotto.precision == pytest.approx(1 / 3)
    assert m.gruppo.f1 == 1.0


def test_le_righe_non_prodotto_non_formano_coppie() -> None:
    g = golden({"s1": [("latte", "latte"), NP, ("latte", "latte"), NP]})
    p = predizione(
        [
            riga("s1", 1, "p1", "g1"),
            riga("s1", 2, None, passo=Passo.NON_PRODOTTO),
            riga("s1", 3, "p1", "g1"),
            riga("s1", 4, None, passo=Passo.NON_PRODOTTO),
        ]
    )

    m = valuta_matching(g, p)

    assert (m.prodotto.giuste, m.prodotto.predette, m.prodotto.attese) == (1, 1, 1)
    assert (m.gruppo.giuste, m.gruppo.predette, m.gruppo.attese) == (1, 1, 1)


def test_un_sacchetto_preso_per_prodotto_forma_una_coppia_sbagliata() -> None:
    g = golden({"s1": [("latte", "latte"), NP]})
    p = predizione([riga("s1", 1, "p1", "g1"), riga("s1", 2, "p1", "g1", Passo.TRIGRAMMI)])

    m = valuta_matching(g, p)

    assert (m.prodotto.giuste, m.prodotto.predette, m.prodotto.attese) == (0, 1, 0)
    assert m.prodotto.precision == 0.0
    assert m.prodotto.recall is None


def coppia(a: tuple[str, int], b: tuple[str, int], stesso_gruppo: bool) -> dict[str, Any]:
    def rif(r: tuple[str, int]) -> dict[str, Any]:
        return {"scontrino": r[0], "riga": r[1], "testo_grezzo": f"RIGA {r[1]}"}

    return {"a": rif(a), "b": rif(b), "stesso_gruppo": stesso_gruppo}


def test_accuracy_sulle_coppie_stesso_gruppo_si_no() -> None:
    g = golden(
        {
            "s1": [("latte", "latte"), ("pane", "pane"), ("mele", "frutta")],
            "s2": [("latte", "latte"), ("pere", "frutta"), ("riso", "riso")],
        },
        coppie=[
            coppia(("s1", 1), ("s2", 1), True),  # stesso gruppo nel rigioco: giusta
            coppia(("s1", 3), ("s2", 2), True),  # gruppi diversi nel rigioco: sbagliata
            coppia(("s1", 2), ("s2", 1), False),  # gruppi diversi: giusta
            coppia(("s1", 2), ("s2", 3), False),  # s2 riga 3 senza predizione: errore
        ],
    )
    p = predizione(
        [
            riga("s1", 1, "p1", "g1"),
            riga("s1", 2, "p2", "g2"),
            riga("s1", 3, "p3", "g3"),
            riga("s2", 1, "p1", "g1", Passo.ALIAS),
            riga("s2", 2, "p4", "g4"),
        ]
    )

    m = valuta_matching(g, p)

    assert (m.coppie_giuste, m.coppie_totali) == (2, 4)
    assert m.accuracy_coppie == pytest.approx(0.5)


def test_quota_per_passo_e_righe_valutate_n_su_m() -> None:
    g = golden(
        {
            "s1": [("latte", "latte"), NP, ("pane", "pane"), ("mele", "frutta")],
            "s2": [("latte", "latte"), ("pere", "frutta"), ("riso", "riso"), ("sale", "sale")],
        }
    )
    p = predizione(
        [
            riga("s1", 1, "p1", "g1", Passo.MODELLO_NUOVO),
            riga("s1", 2, None, passo=Passo.NON_PRODOTTO),
            riga("s1", 3, "p2", "g2", Passo.MODELLO_NUOVO),
            riga("s1", 4, "p3", "g3", Passo.MODELLO_NUOVO),
            riga("s2", 1, "p1", "g1", Passo.ALIAS),
            riga("s2", 2, "p3", "g3", Passo.TRIGRAMMI),
            riga("s2", 3, None),  # rimasta da abbinare
            # s2 riga 4 senza predizione; una riga fuori dal golden set non conta.
            riga("s9", 1, "p9", "g9"),
        ]
    )

    m = valuta_matching(g, p)

    assert (m.valutate, m.annotate) == (7, 8)
    assert m.per_passo == {
        Passo.NON_PRODOTTO: 1,
        Passo.ALIAS: 1,
        Passo.TRIGRAMMI: 1,
        Passo.MODELLO_NUOVO: 3,
        None: 1,
    }
    assert m.quota(Passo.MODELLO_NUOVO) == pytest.approx(3 / 8)
    assert m.quota(Passo.MODELLO_CANDIDATI) == 0.0
    assert m.senza_modello == 3  # regola, alias, trigrammi


D = Decimal
GRIGLIA = [D("0.60"), D("0.70"), D("0.80"), D("0.90"), D("0.95")]


def golden_tre_scontrini() -> GoldenMatching:
    return golden(
        {
            "s1": [("latte", "latte"), ("pane", "pane")],
            "s2": [("latte", "latte"), ("pane", "pane"), ("pane-bio", "pane")],
            "s3": [("latte", "latte"), ("pane", "pane"), ("latte", "latte")],
        }
    )


def test_curva_precision_soglia_e_soglia_alta_proposta() -> None:
    # Il prodotto giusto di una riga è quello dato dal rigioco alle righe precedenti con la
    # stessa etichetta: latte → p1, pane → p2; pane-bio non c'era, quindi è nuovo.
    p = predizione(
        [
            riga("s1", 1, "p1", "g1"),
            riga("s1", 2, "p2", "g2"),
            # Somiglianza del primo candidato e se è il prodotto giusto:
            riga("s2", 1, "p1", "g1", Passo.TRIGRAMMI, [("p1", "0.95")]),  # 0,95 giusto
            riga("s2", 2, "p2", "g2", Passo.TRIGRAMMI, [("p2", "0.92"), ("p1", "0.5")]),  # giusto
            riga("s2", 3, "p3", "g2", Passo.MODELLO_NUOVO, [("p2", "0.85")]),  # nuovo: sbagliato
            riga("s3", 1, "p1", "g1", Passo.MODELLO_CANDIDATI, [("p1", "0.75")]),  # giusto
            riga("s3", 2, "p2", "g2", Passo.MODELLO_CANDIDATI, [("p1", "0.65"), ("p2", "0.6")]),
            # Una riga risolta per alias non passa dai trigrammi: fuori dalla curva.
            riga("s3", 3, "p1", "g1", Passo.ALIAS, [("p2", "0.99")]),
        ]
    )

    m = valuta_matching(golden_tre_scontrini(), p, GRIGLIA)

    assert [(c.soglia, c.righe, c.giuste) for c in m.curva] == [
        (D("0.60"), 5, 3),
        (D("0.70"), 4, 3),
        (D("0.80"), 3, 2),
        (D("0.90"), 2, 2),
        (D("0.95"), 1, 1),
    ]
    assert m.soglia_alta_proposta == D("0.90")
    punto = next(c for c in m.curva if c.soglia == m.soglia_alta_proposta)
    assert punto.precision is not None and punto.precision >= 0.95


def test_nessuna_soglia_alta_se_la_precision_non_arriva_mai_a_095() -> None:
    p = predizione(
        [
            riga("s1", 1, "p1", "g1"),
            riga("s1", 2, "p2", "g2", Passo.TRIGRAMMI, [("p1", "0.99")]),
        ]
    )

    m = valuta_matching(golden({"s1": [("latte", "latte"), ("pane", "pane")]}), p, GRIGLIA)

    assert m.soglia_alta_proposta is None
    assert m.curva[-1].precision == 0.0


def test_soglia_bassa_proposta_sotto_la_quale_il_prodotto_giusto_e_raro_tra_i_candidati() -> None:
    g = golden(
        {
            "s1": [("a", "a"), ("b", "b"), ("c", "c")],
            "s2": [("d", "d"), ("a", "a"), ("e", "e"), ("b", "b"), ("c", "c")],
        }
    )
    p = predizione(
        [
            # Catalogo vuoto: nessun candidato, somiglianza 0, prodotti nuovi.
            riga("s1", 1, "p1", "g1"),
            riga("s1", 2, "p2", "g2"),
            riga("s1", 3, "p3", "g3"),
            riga("s2", 1, "p4", "g4", candidati=[("p1", "0.15")]),  # d è nuovo: non è un mancato
            riga("s2", 2, "p5", "g1", candidati=[("p2", "0.25")]),  # p1 non tra i candidati
            riga("s2", 3, "p6", "g6", candidati=[("p1", "0.35")]),  # e è nuovo
            # b → p2 e c → p3 sono tra i candidati: si troverebbero.
            riga("s2", 4, "p2", "g2", Passo.MODELLO_CANDIDATI, [("p1", "0.45"), ("p2", "0.40")]),
            riga("s2", 5, "p3", "g3", Passo.MODELLO_CANDIDATI, [("p3", "0.55")]),
        ]
    )

    m = valuta_matching(g, p, [D("0.20"), D("0.30"), D("0.40"), D("0.50"), D("0.60")])

    assert [(s.soglia, s.righe, s.trovabili) for s in m.sotto_soglia] == [
        (D("0.20"), 4, 0),
        (D("0.30"), 5, 0),
        (D("0.40"), 6, 0),
        (D("0.50"), 7, 1),
        (D("0.60"), 8, 2),
    ]
    assert m.soglia_bassa_proposta == D("0.40")
    punto = next(s for s in m.sotto_soglia if s.soglia == m.soglia_bassa_proposta)
    assert punto.quota is not None and punto.quota < 0.05


@pytest.mark.parametrize(
    ("voce", "messaggio"),
    [
        (riga("s1", 1, None, passo=Passo.TRIGRAMMI), "ha prodotto e gruppo"),
        (riga("s1", 1, "p1", "g1", Passo.NON_PRODOTTO), "non ha prodotto né gruppo"),
        (riga("s1", 1, None, candidati=[("p", "0.5")] * 11), "at most 10"),
        (riga("s1", 1, None, candidati=[("p", "1.2")]), "less than or equal to 1"),
    ],
)
def test_formato_della_riga_rigiocata(voce: dict[str, Any], messaggio: str) -> None:
    with pytest.raises(ValueError, match=messaggio):
        predizione([voce])


def test_una_riga_rigiocata_due_volte_non_e_valida() -> None:
    with pytest.raises(ValueError, match="ripetuta"):
        predizione([riga("s1", 1, "p1", "g1"), riga("s1", 1, "p1", "g1", Passo.ALIAS)])


def test_senza_rigioco_nessuna_riga_valutata_e_tutto_conta_come_errore() -> None:
    g = golden({"s1": [("latte", "latte"), ("latte", "latte")]}, coppie=[])

    m = valuta_matching(g, None)

    assert (m.valutate, m.annotate) == (0, 2)
    assert m.prodotto.recall == 0.0
    assert m.prodotto.precision is None
    assert m.prodotto.f1 == 0.0  # coppie attese e nessuna trovata: F1 nullo, non n/d


def test_nel_tempo_quota_auto_accettata_e_giuste_per_scontrino() -> None:
    g = golden(
        {
            "s1": [("latte", "latte"), ("pane", "pane"), NP],
            "s2": [("latte", "latte"), ("pane", "pane"), ("uova", "uova")],
        }
    )
    p = predizione(
        [
            riga("s1", 1, "p1"),
            riga("s1", 2, "p2"),
            riga("s1", 3, None, passo=Passo.NON_PRODOTTO),
            riga("s2", 1, "p1", passo=Passo.ALIAS),
            riga("s2", 2, "p1", passo=Passo.TRIGRAMMI),  # pane abbinato al latte: sbagliata
            riga("s2", 3, "p3"),
            riga("s9", 1, "p9"),  # non annotata: ignorata
        ]
    )

    punti = nel_tempo(g, p)

    assert [(x.scontrino, x.righe, x.auto, x.giuste) for x in punti] == [
        ("s1", 3, 0, 0),  # il «non prodotto» per regola non è auto-accettazione
        ("s2", 3, 2, 1),
    ]
    assert punti[1].quota == 2 / 3 and punti[1].precision == 0.5
