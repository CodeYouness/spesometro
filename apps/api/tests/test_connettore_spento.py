"""Senza `MCP_INDIRIZZO` il connettore non esiste (ADR 0038)."""

import pytest
from fastapi.testclient import TestClient
from spesometro_api.main import app
from spesometro_web.connettore.server import PERCORSI


@pytest.mark.parametrize("percorso", PERCORSI)
def test_i_percorsi_del_connettore_non_rispondono(percorso: str) -> None:
    with TestClient(app, follow_redirects=False) as client:
        risposta = client.get(percorso)
    # Come ogni percorso che non esiste: senza sessione si va al login.
    assert risposta.status_code in (302, 307)
    assert risposta.headers["location"].startswith("/login")
