import os

import pytest

# Valori finti: l'engine non si connette finché non serve, nessuna rete nei test.
os.environ.setdefault("NICEGUI_STORAGE_SECRET", "solo-per-i-test-solo-per-i-test-solo")
os.environ.setdefault("SUPABASE_URL", "https://prog.supabase.co")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")
os.environ.setdefault("SUPABASE_SECRET_KEY", "sb_secret_test")
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/db")
# Le chiavi dei provider scelti (visione ed estrazione, testo e matching) sono obbligatorie
# all'avvio; il worker non le usa mai qui (database irraggiungibile, nessun `Job`).
os.environ.setdefault("VISION_PROVIDER", "anthropic")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test")
os.environ.setdefault("TEXT_PROVIDER", "mistral")
os.environ.setdefault("MISTRAL_API_KEY", "mistral-test")


@pytest.fixture(autouse=True)
def salute_senza_memoria(monkeypatch: pytest.MonkeyPatch) -> None:
    """`/health` tiene l'esito 5 secondi: ogni test parte da zero."""
    from spesometro_api import main
    from spesometro_api.salute import ProvaCondivisa

    monkeypatch.setattr(main, "_salute", ProvaCondivisa(main._prova_il_database))
