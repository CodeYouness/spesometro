"""Senza `MCP_INDIRIZZO` il connettore non esiste (ADR 0038)."""

import pytest
from fastapi.testclient import TestClient
from spesometro_api.main import app
from spesometro_web.connettore.server import PERCORSI


@pytest.mark.parametrize("percorso", PERCORSI)
def test_i_percorsi_del_connettore_non_rispondono(percorso: str) -> None:
    with TestClient(app, follow_redirects=False) as client:
        assert client.get(percorso).status_code == 404
        assert client.post(percorso, json={}).status_code == 404
