"""Scelta del provider all'avvio: `VISION_PROVIDER` e la chiave corrispondente."""

import pytest
from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.selezione import ErroreConfigurazioneProvider, crea_provider


def test_il_default_e_anthropic() -> None:
    provider = crea_provider({"ANTHROPIC_API_KEY": "chiave-finta"})

    assert isinstance(provider, ProviderAnthropic)


def test_anthropic_esplicito() -> None:
    provider = crea_provider({"VISION_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "chiave-finta"})

    assert isinstance(provider, ProviderAnthropic)


def test_valore_sconosciuto_e_un_errore_che_elenca_i_valori_ammessi() -> None:
    with pytest.raises(ErroreConfigurazioneProvider, match=r"VISION_PROVIDER.*'gpt'.*anthropic"):
        crea_provider({"VISION_PROVIDER": "gpt", "ANTHROPIC_API_KEY": "chiave-finta"})


@pytest.mark.parametrize("env", [{}, {"ANTHROPIC_API_KEY": ""}, {"ANTHROPIC_API_KEY": "  "}])
def test_chiave_mancante_o_vuota_e_un_errore_che_nomina_la_variabile(env: dict[str, str]) -> None:
    with pytest.raises(ErroreConfigurazioneProvider, match="ANTHROPIC_API_KEY"):
        crea_provider(env)


def test_senza_argomenti_legge_l_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VISION_PROVIDER", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chiave-finta")

    assert isinstance(crea_provider(), ProviderAnthropic)

    monkeypatch.delenv("ANTHROPIC_API_KEY")
    with pytest.raises(ErroreConfigurazioneProvider):
        crea_provider()


def test_mistral_con_la_sua_chiave() -> None:
    from spesometro_core.provider.mistral_provider import ProviderMistral

    provider = crea_provider({"VISION_PROVIDER": "mistral", "MISTRAL_API_KEY": "chiave-finta"})

    assert isinstance(provider, ProviderMistral)


def test_mistral_senza_chiave_e_un_errore_che_nomina_la_variabile() -> None:
    with pytest.raises(ErroreConfigurazioneProvider, match="MISTRAL_API_KEY"):
        crea_provider({"VISION_PROVIDER": "mistral", "ANTHROPIC_API_KEY": "chiave-finta"})
