"""`/health` col database vero (Postgres usa e getta): `GET` e `HEAD` rispondono 200."""

import pytest
from fastapi.testclient import TestClient
from spesometro_api import main
from spesometro_db import create_engine


@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
def test_col_database_su_health_risponde_200(
    database_url: str, monkeypatch: pytest.MonkeyPatch, metodo: str
) -> None:
    monkeypatch.setattr(main, "_engine", create_engine(database_url, pool_size=1))
    # Senza `with`: niente ciclo di vita (worker e checkpointer), solo la route.
    client = TestClient(main.app)

    risposta = client.request(metodo, "/health")

    assert risposta.status_code == 200
    if metodo == "GET":
        assert risposta.json() == {"status": "ok"}
