import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

# Pydantic (schemi di dominio condivisi da app, worker ed eval), Pillow (riduzione dell'immagine,
# ADR 0007) e gli SDK dei provider con le tracce (Anthropic, LangSmith; ADR 0012) sono le uniche
# dipendenze ammesse (SPEC, Moduli); web e DB restano fuori da `core`.
# `tzdata` sono solo dati (i fusi per `zoneinfo`): né web né DB. `pypdfium2` rasterizza i PDF
# dei volantini (spec del salvataggio dei volantini): né web né DB.
AMMESSE = {"pydantic", "pillow", "anthropic", "langsmith", "mistralai", "tzdata", "pypdfium2"}
VIETATI = ("nicegui", "fastapi", "starlette", "sqlalchemy", "asyncpg", "psycopg", "httpx", "httpx2")
# Moduli puri: non caricano nemmeno gli SDK (e quindi `httpx2`). Il pacchetto `provider`
# si importa solo per percorso esplicito e non è riesportato da `spesometro_core/__init__.py`.
MODULI_PURI = [
    "redazione",
    "riduzione_immagine",
    "estrazione_scontrino",
    "errori_estrazione",
    "provider.base",
    "offerte_volantino",
    "testata_volantino",
    "rasterizzazione",
    "verdetto",
    "indice_prezzi",
    "lista",
    "guardrail",
]


def test_core_dipende_solo_da_sdk_dei_provider_pydantic_e_pillow() -> None:
    """`packages/core` non dipende da web o DB (SPEC §7): solo le dipendenze ammesse, pinnate."""
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    dependencies = tomllib.loads(pyproject.read_text())["project"]["dependencies"]

    nomi = {d.split("==")[0] for d in dependencies}
    assert nomi == AMMESSE
    assert all("==" in d for d in dependencies)


@pytest.mark.parametrize("modulo", MODULI_PURI)
def test_importare_il_modulo_non_carica_moduli_web_o_db(modulo: str) -> None:
    codice = (
        f"import sys; import spesometro_core.{modulo}; "
        f"print([m for m in {VIETATI!r} if m in sys.modules])"
    )
    risultato = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True)

    assert risultato.returncode == 0, risultato.stderr
    assert risultato.stdout.strip() == "[]"
