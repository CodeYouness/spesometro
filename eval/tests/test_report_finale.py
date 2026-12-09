"""Report finale di `make eval`, tetto di spesa e controlli iniziali (eval-finale 07)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_eval.caricamento import carica_golden, carica_golden_matching
from spesometro_eval.cli import main
from spesometro_eval.corsa_chat import PredizioneChat, RispostaRegistrata, scrivi_predizione
from spesometro_eval.corsa_simulatore import EsitoFamiglia, PredizioneSimulatore, scrivi_seme
from spesometro_eval.corsa_simulatore import scrivi_predizione as scrivi_simulatore
from spesometro_eval.golden_chat import carica_golden_chat
from spesometro_eval.modelli import PredizioneScontrino
from spesometro_eval.report_finale import (
    costi_per_provider,
    costruisci_report_finale,
    leggi_corsa,
)

GOLDEN = Path(__file__).resolve().parents[1] / "golden"
OGGI = date(2026, 12, 8)


def _corsa_finta(cartella: Path, dati: Path) -> None:
    """Estrazione perfetta degli scontrini con Haiku, due giri di chat Mistral, simulatore."""
    golden = carica_golden(GOLDEN, dati)
    haiku = cartella / "claude-haiku-5-5"
    haiku.mkdir(parents=True)
    for file, annotazione in golden.scontrini:
        predizione = PredizioneScontrino(
            **annotazione.model_dump(),
            modello="claude-haiku-5-5",
            versione_prompt="scontrino-v2",
            costo_usd=Decimal("0.01"),
        )
        (haiku / file.name).write_text(predizione.model_dump_json())
    chat = carica_golden_chat(GOLDEN)
    for giro in (1, 2):
        corsa = PredizioneChat(
            modello="mistral-small-2603",
            versione_prompt="chat-v2",
            oggi=OGGI,
            versione_golden=chat.versione,
            costo_embedding_usd=Decimal("0.001"),
            risposte=[
                RispostaRegistrata(
                    id=d.id,
                    domanda=d.domanda,
                    testo="non lo so",
                    errore=False,
                    tool_chiamati=[],
                    ricerche=[],
                    costo_usd=Decimal("0.002"),
                    tempo_s=1.0,
                )
                for d in chat.domande
            ],
        )
        scrivi_predizione(cartella, corsa, giro=giro)
    for seme in (1, 2):
        predizione = PredizioneSimulatore(
            seme=seme,
            famiglie=1,
            oggi=OGGI,
            esiti=[EsitoFamiglia(indice=0, magazzino=[], verdetti=[], proposte=[])],
        )
        if seme == 1:
            scrivi_simulatore(cartella / "simulatore", predizione)
        scrivi_seme(cartella / "simulatore", predizione)


def test_costi_per_provider_con_embedding_della_chat_a_mistral(tmp_path: Path) -> None:
    _corsa_finta(tmp_path / "corsa", tmp_path / "data")
    corsa = leggi_corsa(tmp_path / "corsa")
    n_scontrini = len(corsa.estrazione.scontrini)
    domande = len(carica_golden_chat(GOLDEN).domande)

    costi = costi_per_provider(corsa)

    assert costi["anthropic"] == Decimal("0.01") * n_scontrini
    assert costi["mistral"] == 2 * (Decimal("0.002") * domande + Decimal("0.001"))


def test_report_finale_riepilogo_di_otto_righe_sezioni_e_costo(tmp_path: Path) -> None:
    _corsa_finta(tmp_path / "corsa", tmp_path / "data")
    golden = carica_golden(GOLDEN, tmp_path / "data")

    report = costruisci_report_finale(
        oggi=OGGI,
        commit="abc1234",
        golden=golden,
        matching=carica_golden_matching(GOLDEN, golden.scontrini),
        golden_chat=carica_golden_chat(GOLDEN),
        corsa=leggi_corsa(tmp_path / "corsa"),
        confronti=["report-ripetizioni-1-2026-12-05.md"],
    )

    riepilogo = report.split("## Riepilogo")[1].split("\n## ")[0]
    righe = [r for r in riepilogo.splitlines() if r.startswith("| ") and "Modulo" not in r]
    assert [r.split(" | ")[0][2:] for r in righe] == [
        "Estrazione scontrini",
        "Estrazione volantini",
        "Matching",
        "Magazzino",
        "Forecasting",
        "Verdetto offerte",
        "Carrello",
        "Chat",
    ]
    assert "cifre errate 0,0%" in righe[0]
    assert "sulle righe allineate 0,0%" in righe[0] and "non allineate 0,0%" in righe[0]
    assert "non misurato in questa corsa" in righe[2]
    assert "(2 giri)" in righe[7]
    sezioni = [r[3:] for r in report.splitlines() if r.startswith("## ")]
    assert sezioni[:8] == [
        "Riepilogo",
        "Estrazione: scontrini e volantini",
        "Magazzino",
        "Simulatore su più semi",
        "Forecasting",
        "Verdetto offerte",
        "Carrello",
        "Limiti del simulatore",
    ]
    assert "| Cifre errate sulle righe allineate | 0,0% | 0,0–0,0% |" in report
    assert "2 semi (1–2)" in report
    # Rifiniture 13: minacce alla validità e confronti tra modelli dichiarati equi o no.
    for sezione in ("Minacce alla validità", "Confronti tra modelli: equi o no"):
        assert sezione in sezioni
    minacce = report.split("## Minacce alla validità")[1].split("\n## ")[0]
    for parola in ("precompilat", "volantino-v2", "chat-v3", "errori di estrazione"):
        assert parola in minacce
    equi = report.split("## Confronti tra modelli: equi o no")[1].split("\n## ")[0]
    assert "| sì |" in equi and "| no |" in equi
    assert "\n# " not in report.split("\n", 1)[1]  # un solo titolo di primo livello
    assert "Commit `abc1234`" in report
    assert "| **Totale** |" in report
    assert "[report-ripetizioni-1-2026-12-05.md](report-ripetizioni-1-2026-12-05.md)" in report


def test_spesa_oltre_il_tetto_ferma_make_eval(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _corsa_finta(tmp_path / "corsa", tmp_path / "data")
    corsa = str(tmp_path / "corsa")

    assert main(["spesa", "--predizioni", corsa, "--tetto", "1.00"]) == 0
    assert main(["spesa", "--predizioni", corsa, "--tetto", "0.01"]) == 1
    assert "oltre il tetto" in capsys.readouterr().err


def test_controlla_vuole_le_chiavi_e_un_postgres_locale(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("MISTRAL_API_KEY", "finta")
    assert main(["controlla", "--database-url", "postgresql://u@127.0.0.1/p"]) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err

    monkeypatch.setenv("ANTHROPIC_API_KEY", "finta")
    assert main(["controlla", "--database-url", "postgresql://u@db.esempio.test/p"]) == 1
    assert main(["controlla", "--database-url", "postgresql://u@127.0.0.1/p"]) == 0
