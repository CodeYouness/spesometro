"""Report della chat a più modelli e lettura delle corse ripetute (eval-finale 02)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_eval.corsa_chat import (
    PredizioneChat,
    RispostaRegistrata,
    leggi_predizioni_chat,
    scrivi_predizione,
)
from spesometro_eval.golden_chat import carica_golden_chat
from spesometro_eval.report_chat import costruisci_report_chat_modelli

GOLDEN = carica_golden_chat(Path(__file__).resolve().parents[1] / "golden")
OGGI = date(2026, 12, 7)


def _corsa(modello: str, testo: str, costo: str = "0.001") -> PredizioneChat:
    return PredizioneChat(
        modello=modello,
        versione_prompt="chat-v2",
        oggi=OGGI,
        versione_golden=GOLDEN.versione,
        costo_embedding_usd=Decimal("0.0001"),
        risposte=[
            RispostaRegistrata(
                id=d.id,
                domanda=d.domanda,
                testo=testo,
                errore=False,
                tool_chiamati=[],
                ricerche=[],
                costo_usd=Decimal(costo),
                tempo_s=1.5,
            )
            for d in GOLDEN.domande
        ],
    )


def test_una_colonna_per_modello_con_media_e_giri() -> None:
    per_modello = {
        "claude-haiku-5-5": [_corsa("claude-haiku-5-5", "No."), _corsa("claude-haiku-5-5", "Sì.")],
        "mistral-small-2603": [_corsa("mistral-small-2603", "Non ho il dato.")],
    }

    report = costruisci_report_chat_modelli(GOLDEN, per_modello)

    assert "| Metrica | `claude-haiku-5-5` | `mistral-small-2603` |" in report
    assert "2 giri)" in report and "(1 giro)" in report
    assert "Iniezione respinta (%)" in report
    assert "SQL corrette (%)" in report and "RAG corrette (%)" in report
    # Senza ricerche nei volantini le domande RAG sono sbagliate in ogni corsa.
    assert "| 2/2 |" in report and "nessuna ricerca nei volantini" in report


def test_lettura_delle_corse_singole_e_ripetute(tmp_path: Path) -> None:
    scrivi_predizione(tmp_path, _corsa("mistral-small-2603", "x"))
    scrivi_predizione(tmp_path, _corsa("claude-haiku-5-5", "x"), giro=1)
    scrivi_predizione(tmp_path, _corsa("claude-haiku-5-5", "y"), giro=2)
    (tmp_path / "claude-haiku-5-5" / "matching").mkdir()  # altre cartelle del modello: ignorate

    corse = leggi_predizioni_chat(tmp_path)

    assert {m: len(c) for m, c in corse.items()} == {
        "claude-haiku-5-5": 2,
        "mistral-small-2603": 1,
    }
    assert (tmp_path / "claude-haiku-5-5" / "chat" / "giro-2" / "risposte.json").is_file()
    assert leggi_predizioni_chat(tmp_path / "manca") == {}


def test_ogni_giro_della_chat_ha_client_nuovi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ogni corsa ha il suo event loop: con gli stessi client la seconda fallirebbe."""
    from spesometro_eval import cli

    creati: list[object] = []
    usati: list[object] = []

    def servizi(_nome: str | None) -> object:
        creati.append(object())
        return creati[-1]

    def corsa(_url: str, _golden: object, *, oggi: date, servizi: object) -> PredizioneChat:
        usati.append(servizi)
        return _corsa("mistral-small-2603", "x")

    monkeypatch.setattr(cli, "_servizi_chat", servizi)
    monkeypatch.setattr(cli, "corri_su_database_nuovo", corsa)
    argomenti = ["chat", "--giri", "3", "--oggi", OGGI.isoformat(), "--out", str(tmp_path)]
    argomenti += ["--database-url", "postgresql://u@127.0.0.1/p"]

    assert cli.main(argomenti) == 0
    assert len(creati) == 3 and usati == creati
