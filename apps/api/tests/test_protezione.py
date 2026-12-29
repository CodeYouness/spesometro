"""Protezione delle pagine via HTTP sull'app vera (nessuna rete: l'engine non si connette)."""

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from spesometro_api.main import app


@pytest.fixture
def client():
    with TestClient(app, follow_redirects=False) as client:
        yield client


def test_senza_sessione_si_viene_rimandati_al_login_col_percorso_di_ritorno(client) -> None:
    risposta = client.get("/qualcosa?a=1&b=2")

    assert risposta.status_code in (302, 307)
    posizione = urlsplit(risposta.headers["location"])
    assert posizione.path == "/login"
    assert parse_qs(posizione.query) == {"redirect_to": ["/qualcosa?a=1&b=2"]}


def test_la_home_senza_sessione_rimanda_al_login(client) -> None:
    risposta = client.get("/")

    assert urlsplit(risposta.headers["location"]).path == "/login"


@pytest.mark.parametrize("percorso", ["/login", "/privacy"])
def test_percorsi_pubblici_rispondono_senza_sessione(client, percorso: str) -> None:
    assert client.get(percorso).status_code == 200


@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
def test_health_risponde_senza_sessione_e_senza_rimandare_al_login(client, metodo: str) -> None:
    # Col database finto risponde 503 (`test_health.py`), ma mai col login.
    risposta = client.request(metodo, "/health")

    assert risposta.status_code == 503
    assert "location" not in risposta.headers


def test_gli_asset_interni_di_nicegui_non_sono_rimandati_al_login(client) -> None:
    risposta = client.get("/_nicegui/0/qualcosa-che-non-esiste")

    assert "location" not in risposta.headers


def test_il_cookie_di_sessione_viaggia_solo_su_https(client) -> None:
    cookie = client.get("/login").headers["set-cookie"].lower()

    assert "secure" in cookie
    assert "httponly" in cookie
    assert cookie.startswith("__host-session=")
    assert "path=/;" in cookie
    assert "domain" not in cookie


@pytest.mark.parametrize("percorso", ["/", "/login", "/privacy", "/health", "/mcp", "/stile/x"])
def test_ogni_risposta_ha_le_intestazioni_di_sicurezza(client, percorso: str) -> None:
    intestazioni = client.get(percorso).headers

    assert intestazioni["strict-transport-security"] == "max-age=31536000"
    assert intestazioni["x-content-type-options"] == "nosniff"
    assert intestazioni["content-security-policy"] == "frame-ancestors 'none'"
    assert intestazioni["referrer-policy"] == "same-origin"


@pytest.mark.parametrize("percorso", ["/docs", "/redoc", "/openapi.json"])
def test_lo_schema_dell_api_non_e_pubblicato(client, percorso: str) -> None:
    risposta = client.get(percorso)

    assert urlsplit(risposta.headers["location"]).path == "/login"
