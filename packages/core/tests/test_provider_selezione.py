"""Scelta del provider all'avvio: `VISION_PROVIDER` / `TEXT_PROVIDER` e la chiave corrispondente."""

import pytest
from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.mistral_provider import ProviderMistral
from spesometro_core.provider.selezione import (
    ErroreConfigurazioneProvider,
    crea_provider,
    crea_provider_testo,
)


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


# Modello di testo del matching: `TEXT_PROVIDER`, indipendente da `VISION_PROVIDER`.


def test_testo_il_default_e_haiku_con_effort_xhigh() -> None:
    provider = crea_provider_testo({"ANTHROPIC_API_KEY": "chiave-finta"})

    assert isinstance(provider, ProviderAnthropic)
    assert (provider.modello, provider.effort) == ("claude-haiku-5-5", "xhigh")


def test_testo_due_tentativi_interi_stanno_nel_lease_del_job() -> None:
    client = crea_provider_testo({"ANTHROPIC_API_KEY": "chiave-finta"}).client

    assert (client.timeout, client.max_retries) == (120.0, 1)
    assert client.timeout * (client.max_retries + 1) < 300  # `DURATA_LEASE` in spesometro_db


def test_la_visione_tiene_l_effort_medium() -> None:
    provider = crea_provider({"ANTHROPIC_API_KEY": "chiave-finta"})

    assert isinstance(provider, ProviderAnthropic)
    assert provider.effort == "medium"


def test_testo_mistral_selezionabile() -> None:
    provider = crea_provider_testo({"TEXT_PROVIDER": "mistral", "MISTRAL_API_KEY": "k"})

    assert isinstance(provider, ProviderMistral)
    assert provider.modello == "mistral-small-2603"


def test_testo_e_visione_sono_indipendenti() -> None:
    env = {
        "VISION_PROVIDER": "mistral",
        "TEXT_PROVIDER": "anthropic",
        "ANTHROPIC_API_KEY": "chiave-a",
        "MISTRAL_API_KEY": "chiave-m",
    }

    assert isinstance(crea_provider(env), ProviderMistral)
    assert isinstance(crea_provider_testo(env), ProviderAnthropic)
    # `VISION_PROVIDER` non sposta il default del testo, e viceversa.
    assert isinstance(crea_provider_testo({**env, "TEXT_PROVIDER": ""}), ProviderAnthropic)
    assert isinstance(crea_provider({**env, "VISION_PROVIDER": ""}), ProviderAnthropic)


def test_testo_valore_sconosciuto_e_un_errore_che_nomina_text_provider() -> None:
    with pytest.raises(ErroreConfigurazioneProvider, match=r"^TEXT_PROVIDER='gpt'.*mistral"):
        crea_provider_testo({"TEXT_PROVIDER": "gpt", "ANTHROPIC_API_KEY": "chiave-finta"})


@pytest.mark.parametrize(
    ("env", "variabile"),
    [
        ({}, "ANTHROPIC_API_KEY"),
        ({"ANTHROPIC_API_KEY": "  ", "MISTRAL_API_KEY": "chiave-finta"}, "ANTHROPIC_API_KEY"),
        ({"TEXT_PROVIDER": "mistral", "ANTHROPIC_API_KEY": "chiave-finta"}, "MISTRAL_API_KEY"),
    ],
)
def test_testo_chiave_mancante_e_un_errore_che_nomina_la_variabile(
    env: dict[str, str], variabile: str
) -> None:
    with pytest.raises(ErroreConfigurazioneProvider, match=f"^{variabile} mancante.*TEXT_PROVIDER"):
        crea_provider_testo(env)


def test_testo_nessun_messaggio_contiene_il_valore_di_una_chiave() -> None:
    segreti = {"ANTHROPIC_API_KEY": "sk-ant-segreta", "MISTRAL_API_KEY": "segreta-mistral"}
    configurazioni = [
        {"TEXT_PROVIDER": "gpt", **segreti},
        {"TEXT_PROVIDER": "mistral", "ANTHROPIC_API_KEY": segreti["ANTHROPIC_API_KEY"]},
        {"MISTRAL_API_KEY": segreti["MISTRAL_API_KEY"]},
    ]

    for env in configurazioni:
        with pytest.raises(ErroreConfigurazioneProvider) as errore:
            crea_provider_testo(env)
        assert "segreta" not in str(errore.value)


def test_testo_senza_argomenti_legge_l_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEXT_PROVIDER", raising=False)
    monkeypatch.setenv("VISION_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chiave-finta")

    assert isinstance(crea_provider_testo(), ProviderAnthropic)

    monkeypatch.setenv("TEXT_PROVIDER", "mistral")
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    with pytest.raises(ErroreConfigurazioneProvider, match="MISTRAL_API_KEY"):
        crea_provider_testo()
