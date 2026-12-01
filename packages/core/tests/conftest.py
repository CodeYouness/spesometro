"""Test di `core`: mai tracce LangSmith (né rete né chiavi) e configurazione delle cassette.

LangSmith legge `LANGSMITH_TRACING` una volta sola e la mette in cache: va impostata prima di
qualunque chiamata decorata, quindi qui a livello di modulo e non in una fixture.

Cassette (vcrpy + pytest-recording, ADR 0011): registrate UNA volta, solo su immagini sintetiche
(`sintetici/`), con le chiavi del `.env`:

    uv run --env-file .env pytest <test> --record-mode=once

e rigiocate ovunque senza chiavi e senza rete (`--block-network`, in `addopts`).
"""

import os
from typing import Any

import pytest

os.environ["LANGSMITH_TRACING"] = "false"

# Delle risposte si tiene solo ciò che serve a rigiocarle: niente id di richiesta o di
# organizzazione, niente cookie. Elenco ammesso, non elenco di divieti: un'intestazione nuova del
# servizio non finisce in una cassetta per sbaglio.
INTESTAZIONI_RISPOSTA_AMMESSE = frozenset(
    {"content-type", "retry-after", "retry-after-ms", "x-should-retry"}
)
CORPO_OMESSO = b"<corpo omesso: contiene le immagini>"


def _ripulisci_richiesta(richiesta: Any) -> Any:
    # L'abbinamento è per metodo e URL, non per corpo: il corpo (immagini in base64, anche se
    # sintetiche, e prompt) non serve alla riproduzione e appesantirebbe il repo.
    richiesta.body = CORPO_OMESSO
    return richiesta


def _ripulisci_risposta(risposta: dict[str, Any]) -> dict[str, Any]:
    intestazioni = risposta["headers"]
    risposta["headers"] = {
        nome: valore
        for nome, valore in intestazioni.items()
        if nome.lower() in INTESTAZIONI_RISPOSTA_AMMESSE
    }
    return risposta


@pytest.fixture(scope="module")
def vcr_config() -> dict[str, Any]:
    return {
        "filter_headers": ["authorization", "x-api-key"],
        "match_on": ["method", "uri"],
        "decode_compressed_response": True,
        "before_record_request": _ripulisci_richiesta,
        "before_record_response": _ripulisci_risposta,
    }
