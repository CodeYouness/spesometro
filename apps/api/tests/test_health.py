"""`/health` (guardrail S4, ticket 04): `GET` e `HEAD`, prova il database con `SELECT 1`.

Il database dei test è irraggiungibile (`DATABASE_URL` finto, rete bloccata): senza sostituti
`/health` risponde 503. Il caso col database vero è in `integration/test_health_database.py`.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient
from spesometro_api import main
from spesometro_api.main import app
from spesometro_api.salute import VALIDITA_S, ProvaCondivisa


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


async def test_le_richieste_insieme_condividono_una_prova_e_l_esito_vale_5_secondi() -> None:
    adesso, prove = [100.0], []

    async def prova() -> bool:
        prove.append(adesso[0])
        await asyncio.sleep(0)
        return len(prove) > 1

    salute = ProvaCondivisa(prova, orologio=lambda: adesso[0])

    assert await asyncio.gather(*(salute.esito() for _ in range(20))) == [False] * 20
    adesso[0] += VALIDITA_S - 0.1
    assert await salute.esito() is False
    adesso[0] += 0.1
    assert await salute.esito() is True
    assert len(prove) == 2


async def test_una_prova_annullata_non_blocca_le_altre() -> None:
    parti = asyncio.Event()

    async def prova() -> bool:
        parti.set()
        await asyncio.sleep(0 if annullata.cancelled() else 60)
        return True

    salute = ProvaCondivisa(prova)
    annullata = asyncio.ensure_future(salute.esito())
    await parti.wait()
    annullata.cancel()
    with pytest.raises(asyncio.CancelledError):
        await annullata

    assert await salute.esito() is True
