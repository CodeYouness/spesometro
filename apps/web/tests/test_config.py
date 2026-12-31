from decimal import Decimal

import pytest
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.mistral_provider import ProviderMistral
from spesometro_web.config import Impostazioni

COMPLETE = {
    "SUPABASE_URL": "https://prog.supabase.co",
    "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_x",
    "DATABASE_URL": "postgresql://u:p@h:5432/db",
    "NICEGUI_STORAGE_SECRET": "s",
    "SUPABASE_SECRET_KEY": "sb_secret_x",
    # `VISION_PROVIDER` e `TEXT_PROVIDER` assenti: valgono `anthropic` (ADR 0027), e la sua
    # chiave è obbligatoria.
    "ANTHROPIC_API_KEY": "chiave-finta",
}


def test_legge_le_variabili() -> None:
    impostazioni = Impostazioni.da_ambiente(COMPLETE)

    assert impostazioni.supabase_url == "https://prog.supabase.co"
    assert impostazioni.supabase_chiave_pubblicabile == "sb_publishable_x"
    assert impostazioni.database_url == "postgresql://u:p@h:5432/db"
    assert impostazioni.storage_secret == "s"
    assert impostazioni.supabase_chiave_segreta == "sb_secret_x"
    assert isinstance(impostazioni.provider, ProviderAnthropic)
    assert isinstance(impostazioni.provider_testo, ProviderAnthropic)


@pytest.mark.parametrize("mancante", list(COMPLETE))
@pytest.mark.parametrize("vuota", [False, True])
def test_variabile_mancante_o_vuota_ferma_l_avvio_nominandola(mancante: str, vuota: bool) -> None:
    ambiente = {k: v for k, v in COMPLETE.items() if k != mancante}
    if vuota:
        ambiente[mancante] = ""

    with pytest.raises(RuntimeError, match=mancante):
        Impostazioni.da_ambiente(ambiente)


def test_il_provider_scelto_con_vision_provider_vuole_la_sua_chiave() -> None:
    ambiente = {k: v for k, v in COMPLETE.items() if k != "ANTHROPIC_API_KEY"}
    ambiente["VISION_PROVIDER"] = "mistral"
    ambiente["TEXT_PROVIDER"] = "anthropic"
    ambiente["MISTRAL_API_KEY"] = "chiave-finta-mistral"

    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        Impostazioni.da_ambiente(ambiente)

    impostazioni = Impostazioni.da_ambiente({**ambiente, "ANTHROPIC_API_KEY": "chiave-finta"})
    assert isinstance(impostazioni.provider, ProviderMistral)
    assert isinstance(impostazioni.provider_testo, ProviderAnthropic)


def test_senza_la_chiave_del_provider_di_testo_l_avvio_si_ferma_nominandola() -> None:
    ambiente = {**COMPLETE, "TEXT_PROVIDER": "mistral"}

    with pytest.raises(RuntimeError, match="MISTRAL_API_KEY") as errore:
        Impostazioni.da_ambiente(ambiente)

    assert "TEXT_PROVIDER" in str(errore.value)


def test_un_provider_di_testo_sconosciuto_ferma_l_avvio_nominando_la_variabile() -> None:
    with pytest.raises(RuntimeError, match="TEXT_PROVIDER"):
        Impostazioni.da_ambiente({**COMPLETE, "TEXT_PROVIDER": "gpt"})


def test_un_provider_sconosciuto_ferma_l_avvio_nominando_la_variabile() -> None:
    with pytest.raises(RuntimeError, match="VISION_PROVIDER"):
        Impostazioni.da_ambiente({**COMPLETE, "VISION_PROVIDER": "gpt"})


def test_caricamento_scontrini_assente_vale_acceso() -> None:
    assert Impostazioni.da_ambiente(COMPLETE).caricamento_acceso is True


def test_caricamento_scontrini_vuota_vale_acceso_come_assente() -> None:
    # Come per le altre variabili, vuota equivale a mancante.
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "CARICAMENTO_SCONTRINI": ""})

    assert impostazioni.caricamento_acceso is True


@pytest.mark.parametrize(("valore", "acceso"), [("acceso", True), ("spento", False)])
def test_caricamento_scontrini_accetta_acceso_e_spento(valore: str, acceso: bool) -> None:
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "CARICAMENTO_SCONTRINI": valore})

    assert impostazioni.caricamento_acceso is acceso


@pytest.mark.parametrize("valore", ["off", "Spento", "ACCESO", " acceso", "true", "0"])
def test_un_altro_valore_di_caricamento_scontrini_ferma_l_avvio_nominandola(valore: str) -> None:
    with pytest.raises(RuntimeError, match="CARICAMENTO_SCONTRINI"):
        Impostazioni.da_ambiente({**COMPLETE, "CARICAMENTO_SCONTRINI": valore})


def test_nessuna_chiave_nel_repr() -> None:
    testo = repr(Impostazioni.da_ambiente(COMPLETE))

    assert "chiave-finta" not in testo
    assert "chiave-finta-testo" not in testo


def test_caricamento_volantini_assente_vale_acceso_ed_e_indipendente() -> None:
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "CARICAMENTO_SCONTRINI": "spento"})
    assert impostazioni.caricamento_volantini_acceso is True
    assert impostazioni.caricamento_acceso is False


@pytest.mark.parametrize(("valore", "acceso"), [("acceso", True), ("spento", False), ("", True)])
def test_caricamento_volantini_accetta_acceso_e_spento(valore: str, acceso: bool) -> None:
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "CARICAMENTO_VOLANTINI": valore})
    assert impostazioni.caricamento_volantini_acceso is acceso
    assert impostazioni.caricamento_acceso is True


@pytest.mark.parametrize("valore", ["off", "Spento", "true"])
def test_un_altro_valore_di_caricamento_volantini_ferma_l_avvio_nominandola(valore: str) -> None:
    with pytest.raises(RuntimeError, match="CARICAMENTO_VOLANTINI"):
        Impostazioni.da_ambiente({**COMPLETE, "CARICAMENTO_VOLANTINI": valore})


def test_demo_user_id_assente_o_vuota_vale_nessun_account_demo() -> None:
    assert Impostazioni.da_ambiente(COMPLETE).demo_user_id is None
    assert Impostazioni.da_ambiente({**COMPLETE, "DEMO_USER_ID": ""}).demo_user_id is None


def test_demo_user_id_valida_e_letta_come_uuid() -> None:
    valore = "11111111-2222-3333-4444-555555555555"
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "DEMO_USER_ID": valore})
    assert str(impostazioni.demo_user_id) == valore


def test_demo_user_id_non_valida_ferma_l_avvio_nominandola() -> None:
    with pytest.raises(RuntimeError, match="DEMO_USER_ID"):
        Impostazioni.da_ambiente({**COMPLETE, "DEMO_USER_ID": "demo"})


def test_senza_chiave_mistral_la_chat_e_spenta_con_un_avviso(
    caplog: pytest.LogCaptureFixture,
) -> None:
    impostazioni = Impostazioni.da_ambiente(COMPLETE)

    assert impostazioni.provider_chat is None
    assert impostazioni.incorporatore is None
    assert "MISTRAL_API_KEY mancante" in caplog.text


def test_senza_chiave_mistral_la_chat_e_spenta_anche_con_chat_anthropic() -> None:
    impostazioni = Impostazioni.da_ambiente(COMPLETE | {"CHAT_PROVIDER": "anthropic"})

    assert impostazioni.provider_chat is None


def test_chat_anthropic_usa_haiku_e_gli_embedding_restano_mistral() -> None:
    impostazioni = Impostazioni.da_ambiente(
        COMPLETE | {"MISTRAL_API_KEY": "chiave-finta", "CHAT_PROVIDER": "anthropic"}
    )

    assert isinstance(impostazioni.provider_chat, ProviderAnthropic)
    assert isinstance(impostazioni.incorporatore, ProviderMistral)


def test_chat_provider_sconosciuto_ferma_l_avvio_nominandolo() -> None:
    with pytest.raises(RuntimeError, match="CHAT_PROVIDER"):
        Impostazioni.da_ambiente(
            COMPLETE | {"MISTRAL_API_KEY": "chiave-finta", "CHAT_PROVIDER": "gpt"}
        )


def test_chat_provider_sconosciuto_ferma_l_avvio_anche_senza_chiave_mistral() -> None:
    with pytest.raises(RuntimeError, match="CHAT_PROVIDER"):
        Impostazioni.da_ambiente(COMPLETE | {"CHAT_PROVIDER": "gpt"})


def test_con_chiave_mistral_la_chat_usa_mistral_anche_con_testo_anthropic() -> None:
    impostazioni = Impostazioni.da_ambiente(COMPLETE | {"MISTRAL_API_KEY": "chiave-finta"})

    assert isinstance(impostazioni.provider_chat, ProviderMistral)
    assert isinstance(impostazioni.incorporatore, ProviderMistral)
    assert "chiave-finta" not in repr(impostazioni)


def test_le_variabili_della_privacy_sono_facoltative() -> None:
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "PRIVACY_CONTATTO": "  "})

    assert (impostazioni.privacy_titolare, impostazioni.privacy_contatto) == (None, None)


def test_le_variabili_della_privacy_sono_lette() -> None:
    impostazioni = Impostazioni.da_ambiente(
        {**COMPLETE, "PRIVACY_TITOLARE": "Titolare Finto", "PRIVACY_CONTATTO": "finto@example.org"}
    )

    assert impostazioni.privacy_titolare == "Titolare Finto"
    assert impostazioni.privacy_contatto == "finto@example.org"


def test_connettore_e_catalogo_spenti_di_default() -> None:
    impostazioni = Impostazioni.da_ambiente(COMPLETE)
    assert impostazioni.mcp_indirizzo is None
    assert impostazioni.catalogo_user_id is None


def test_mcp_indirizzo() -> None:
    impostazioni = Impostazioni.da_ambiente({**COMPLETE, "MCP_INDIRIZZO": "https://a.example/"})
    assert impostazioni.mcp_indirizzo is not None
    assert impostazioni.mcp_indirizzo.risorsa == "https://a.example/mcp"
    with pytest.raises(RuntimeError, match="MCP_INDIRIZZO"):
        Impostazioni.da_ambiente({**COMPLETE, "MCP_INDIRIZZO": "https://a.example/mcp"})


def test_catalogo_acceso_solo_con_il_suo_account() -> None:
    utente = "11111111-2222-3333-4444-555555555555"
    con_id = {**COMPLETE, "CATALOGO_USER_ID": utente}
    assert Impostazioni.da_ambiente(con_id).catalogo_user_id is None
    acceso = Impostazioni.da_ambiente({**con_id, "CATALOGO_CONDIVISO": "acceso"})
    assert str(acceso.catalogo_user_id) == utente
    with pytest.raises(RuntimeError, match="CATALOGO_USER_ID"):
        Impostazioni.da_ambiente({**COMPLETE, "CATALOGO_CONDIVISO": "acceso"})
    with pytest.raises(RuntimeError, match="CATALOGO_CONDIVISO"):
        Impostazioni.da_ambiente({**con_id, "CATALOGO_CONDIVISO": "si"})


def test_senza_variabili_valgono_i_limiti_di_default() -> None:
    assert Impostazioni.da_ambiente(COMPLETE).limiti == LIMITI_DEFAULT


def test_i_limiti_si_cambiano_dalle_variabili() -> None:
    limiti = Impostazioni.da_ambiente(
        {
            **COMPLETE,
            "TETTO_UTENTE_USD": "0.75",
            "ALLARME_GLOBALE_USD": "3",
            "QUOTA_PAGINE_GIORNO": "90",
            "QUOTA_SCONTRINI_GIORNO": "",
            "QUOTA_PAGINE_CATALOGO": "240",
        }
    ).limiti

    assert (limiti.tetto_utente_usd, limiti.allarme_globale_usd) == (Decimal("0.75"), 3)
    assert (limiti.pagine_giorno, limiti.scontrini_giorno, limiti.pagine_catalogo) == (90, 15, 240)


@pytest.mark.parametrize(
    ("variabile", "valore"),
    [
        ("TETTO_UTENTE_USD", "un dollaro"),
        ("TETTO_UTENTE_USD", "6"),  # sopra l'allarme di default
        ("ALLARME_GLOBALE_USD", "0"),
        ("QUOTA_PAGINE_GIORNO", "1.5"),
        ("QUOTA_SCONTRINI_GIORNO", "-1"),
        ("QUOTA_PAGINE_CATALOGO", "nan"),
    ],
)
def test_un_limite_non_valido_ferma_l_avvio_nominando_la_variabile(
    variabile: str, valore: str
) -> None:
    with pytest.raises(RuntimeError, match=variabile):
        Impostazioni.da_ambiente({**COMPLETE, variabile: valore})


@pytest.mark.parametrize(
    "ambiente",
    [
        {"INTESTAZIONE_INDIRIZZO": "x-forwarded-for"},
        {"RENDER": "true"},  # su Render il default spegnerebbe i limiti per indirizzo
        {"RENDER": "true", "INTESTAZIONE_INDIRIZZO": ""},
    ],
)
def test_intestazione_dell_indirizzo_sbagliata_ferma_l_avvio(ambiente: dict[str, str]) -> None:
    with pytest.raises(RuntimeError, match="INTESTAZIONE_INDIRIZZO"):
        Impostazioni.da_ambiente(COMPLETE | ambiente)


def test_intestazione_dell_indirizzo_su_render() -> None:
    Impostazioni.da_ambiente(
        COMPLETE | {"RENDER": "true", "INTESTAZIONE_INDIRIZZO": "CF-Connecting-IP"}
    )
