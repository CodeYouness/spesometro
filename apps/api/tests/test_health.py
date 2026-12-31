"""`/health` (guardrail S4, ticket 04): `GET` e `HEAD`, prova il database con `SELECT 1`.

Il database dei test è irraggiungibile (`DATABASE_URL` finto, rete bloccata): senza sostituti
`/health` risponde 503. Il caso col database vero è in `integration/test_health_database.py`.
"""

import pytest
from fastapi.testclient import TestClient
from spesometro_api import main
from spesometro_api.main import app


@pytest.fixture
def database_su(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Il database risponde; restituisce i timeout con cui è stato provato."""
    timeouts: list[float] = []

    async def finto(engine: object, *, entro_s: float) -> bool:
        timeouts.append(entro_s)
        return True

    monkeypatch.setattr(main, "database_raggiungibile", finto)
    return timeouts


def test_health_risponde_200_json_col_database_su(database_su: list[float]) -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"status": "ok"}
    assert database_su == [2.0]


def test_health_risponde_anche_a_head(database_su: list[float]) -> None:
    with TestClient(app) as client:
        response = client.head("/health")

    assert response.status_code == 200
    assert response.content == b""


@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
def test_col_database_irraggiungibile_health_risponde_503(metodo: str) -> None:
    with TestClient(app) as client:
        response = client.request(metodo, "/health")

    assert response.status_code == 503
    if metodo == "GET":
        assert response.json() == {"status": "db"}


def test_col_database_che_non_risponde_in_tempo_health_risponde_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def lento(engine: object, *, entro_s: float) -> bool:
        return False  # ciò che `database_raggiungibile` restituisce dopo il timeout

    monkeypatch.setattr(main, "database_raggiungibile", lento)
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "db"}


@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
def test_vivo_risponde_anche_col_database_irraggiungibile(metodo: str) -> None:
    with TestClient(app) as client:
        response = client.request(metodo, "/vivo", follow_redirects=False)

    assert response.status_code == 200
