"""Report delle ripetizioni e `--modello` dell'eval (confronto tra modelli Claude, 5/12)."""

from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_core.provider.anthropic_provider import MODELLO_ANTHROPIC, ProviderAnthropic
from spesometro_core.provider.finto import ProviderFinto
from spesometro_eval.caricamento import carica_golden
from spesometro_eval.cli import _con_modello
from spesometro_eval.modelli import PredizioneScontrino
from spesometro_eval.rigioco_matching import ErroreRigioco
from spesometro_eval.ripetizioni import Serie, costruisci_report_ripetizioni, leggi_giri

GOLDEN = Path(__file__).parents[1] / "golden"


def _pct(v: float) -> str:
    return f"{v * 100:.1f}"


def test_una_serie_da_media_deviazione_minimo_e_massimo() -> None:
    assert Serie([0.8, 0.9, 1.0]).cella(_pct) == "90.0 ± 10.0 (80.0–100.0, 3 giri)"
    assert Serie([0.5]).cella(_pct) == "50.0 (1 giro)"
    assert Serie([]).cella(_pct) == "n/d"


def test_il_provider_anthropic_tiene_il_modello_pinnato_se_non_se_ne_chiede_un_altro() -> None:
    assert ProviderAnthropic(api_key="finta").modello == MODELLO_ANTHROPIC
    assert ProviderAnthropic(api_key="finta", modello="claude-opus-5-5").modello == (
        "claude-opus-5-5"
    )


def test_modello_cambia_solo_il_provider_anthropic_e_solo_verso_un_modello_a_listino(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "finta")
    anthropic = ProviderAnthropic(api_key="finta")

    assert _con_modello(anthropic, None) is anthropic
    assert _con_modello(anthropic, "claude-sonnet-5-5").modello == "claude-sonnet-5-5"
    with pytest.raises(ErroreRigioco, match="listino"):
        _con_modello(anthropic, "claude-inventato")
    with pytest.raises(ErroreRigioco, match="valgono solo col provider anthropic"):
        _con_modello(ProviderFinto([]), "claude-opus-5-5")


def test_due_giri_perfetti_danno_cento_per_cento_senza_dispersione(tmp_path: Path) -> None:
    golden = carica_golden(GOLDEN, tmp_path / "data")
    for giro in ("giro-1", "giro-2"):
        cartella = tmp_path / giro / "claude-opus-5-5"
        cartella.mkdir(parents=True)
        for file, annotazione in golden.scontrini:
            predizione = PredizioneScontrino(
                **annotazione.model_dump(),
                modello="claude-opus-5-5",
                versione_prompt="scontrino-v2",
                costo_usd=Decimal("0.01"),
            )
            (cartella / file.name).write_text(predizione.model_dump_json())

    per_modello = leggi_giri([tmp_path / "giro-2", tmp_path / "giro-1"])
    report = costruisci_report_ripetizioni(golden, None, per_modello)

    assert [g.giro for g in per_modello["claude-opus-5-5"]] == ["giro-1", "giro-2"]
    assert "| Scontrini: accuratezza `totale` (%) | 100,0 ± 0,0 (100,0–100,0, 2 giri) |" in report
    n = len(golden.scontrini)
    costo = f"{0.01 * n:.4f}".replace(".", ",")
    assert f"| Scontrini: costo per giro (USD) | {costo} ± 0,0000" in report


def test_effort_cambia_solo_l_effort_e_tiene_il_modello(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "finta")
    provider = _con_modello(ProviderAnthropic(api_key="finta"), None, "high")

    assert isinstance(provider, ProviderAnthropic)
    assert (provider.modello, provider.effort) == (MODELLO_ANTHROPIC, "high")
