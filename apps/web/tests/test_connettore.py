"""Connettore MCP senza database: indirizzi, limiti, strumenti, testi (ADR 0038)."""

from datetime import UTC, datetime, timedelta

import pytest
from spesometro_web.connettore import testi
from spesometro_web.connettore.indirizzi import (
    indirizzo_connettore,
    ritorno_ammesso,
    ritorno_registrato,
)
from spesometro_web.connettore.oauth import LUNGHEZZA_NOME, NOME_SCONOSCIUTO, nome_pulito
from spesometro_web.connettore.strumenti import TITOLI, elenco_strumenti
from spesometro_web.finestra import FinestraScorrevole
from spesometro_web.indirizzo import indirizzo_del_chiamante, intestazione_da_ambiente
from starlette.requests import HTTPConnection

ADESSO = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "uri",
    [
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://chatgpt.com/connector/oauth/abc_DEF-123",
        "http://localhost:3118/callback",
        "http://127.0.0.1/callback",
        "http://[::1]:9/callback",
    ],
)
def test_ritorni_ammessi(uri: str) -> None:
    assert ritorno_ammesso(uri)


@pytest.mark.parametrize(
    "uri",
    [
        "https://claude.ai/api/mcp/auth_callback?x=1",
        "https://claude.ai.evil.test/api/mcp/auth_callback",
        "https://claude.ai:8443/api/mcp/auth_callback",
        "https://chatgpt.com/connector/oauth/../../evil",
        "https://chatgpt.com/connector/oauth/a\nb",
        "https://chatgpt.com/connector/oauth/",
        "https://evil.test/callback",
        "http://localhost.evil.test/callback",
        "http://localhost@evil.test/callback",
        "http://evil.test\\@localhost/callback",
        "http://localhost:3118/callback#x",
        "https://localhost/callback",
        "javascript:alert(1)",
        "cursor://callback",
    ],
)
def test_ritorni_rifiutati(uri: str) -> None:
    assert not ritorno_ammesso(uri)


def test_nei_ritorni_locali_la_porta_non_conta_ma_host_e_percorso_si() -> None:
    registrati = ["http://localhost/callback"]
    assert ritorno_registrato("http://localhost:4000/callback", registrati)
    assert not ritorno_registrato("http://127.0.0.1:4000/callback", registrati)
    assert not ritorno_registrato("http://localhost:4000/altro", registrati)
    claude = "https://claude.ai/api/mcp/auth_callback"
    assert not ritorno_registrato(claude.replace(".ai/", ".ai:444/"), [claude])


def test_indirizzo_del_connettore() -> None:
    letto = indirizzo_connettore(" https://Spesometro.example/ ")
    assert (letto.base, letto.risorsa, letto.host) == (
        "https://spesometro.example",
        "https://spesometro.example/mcp",
        "spesometro.example",
    )
    assert indirizzo_connettore("http://localhost:8000").host == "localhost:8000"
    for sbagliato in ("http://spesometro.example", "https://a.b/mcp", "https://u@a.b", "a.b"):
        with pytest.raises(ValueError):
            indirizzo_connettore(sbagliato)


def test_finestra_scorrevole() -> None:
    finestra: FinestraScorrevole[str] = FinestraScorrevole(2, timedelta(minutes=1))
    assert finestra.ammetti("a", ADESSO)
    assert finestra.ammetti("a", ADESSO + timedelta(seconds=30))
    assert not finestra.ammetti("a", ADESSO + timedelta(seconds=59))
    assert finestra.ammetti("b", ADESSO + timedelta(seconds=59))
    assert finestra.ammetti("a", ADESSO + timedelta(seconds=60))


def test_finestra_scorrevole_con_un_massimo_di_chiavi() -> None:
    finestra: FinestraScorrevole[str] = FinestraScorrevole(
        1, timedelta(minutes=1), massimo_chiavi=2
    )
    for i, chiave in enumerate("abc"):
        assert finestra.ammetti(chiave, ADESSO + timedelta(seconds=i))
    assert len(finestra._eventi) == 2
    assert finestra.piena("c", ADESSO + timedelta(seconds=3))
    assert not finestra.piena("a", ADESSO + timedelta(seconds=3))  # uscita per far posto


@pytest.mark.parametrize(
    ("intestazioni", "atteso"),
    [
        ({"x-real-ip": ["100.0.0.7"]}, "100.0.0.7"),
        ({"x-real-ip": [" 100.0.0.7 "], "x-forwarded-for": ["100.0.0.7, 100.0.1.5"]}, "100.0.0.7"),
        ({"x-real-ip": ["2a00:1450::7"]}, "2a00:1450::7"),
        ({"x-real-ip": [""]}, ""),
        ({"x-real-ip": ["10.0.0.1"]}, ""),  # una rete interna
        ({"x-real-ip": ["non-un-indirizzo"], "x-forwarded-for": ["100.0.0.7"]}, ""),
        ({"x-forwarded-for": ["100.0.0.7, 100.0.1.5"]}, ""),  # proxy senza `X-Real-IP`
        ({}, "client"),
    ],
)
def test_l_indirizzo_e_quello_scritto_da_railway(
    intestazioni: dict[str, list[str]], atteso: str
) -> None:
    connessione = HTTPConnection(
        {
            "type": "http",
            "headers": [
                (n.encode(), v.encode()) for n, valori in intestazioni.items() for v in valori
            ],
            "client": ("client", 1),
        }
    )
    assert indirizzo_del_chiamante(connessione, intestazione="x-real-ip") == atteso


def test_su_render_vale_solo_l_intestazione_di_cloudflare() -> None:
    def chiamante(**intestazioni: str) -> str:
        righe = [(n.replace("_", "-").encode(), v.encode()) for n, v in intestazioni.items()]
        connessione = HTTPConnection({"type": "http", "headers": righe, "client": ("client", 1)})
        return indirizzo_del_chiamante(connessione, intestazione="cf-connecting-ip")

    assert chiamante(cf_connecting_ip="100.0.0.7", x_real_ip="100.0.0.9") == "100.0.0.7"
    # `X-Real-IP` la può scrivere chi chiama: senza quella di Cloudflare, nessun indirizzo.
    assert chiamante(x_real_ip="100.0.0.9", x_forwarded_for="100.0.0.9") == ""


def test_intestazione_dell_indirizzo_da_ambiente() -> None:
    assert intestazione_da_ambiente({}) == "x-real-ip"
    assert intestazione_da_ambiente({"INTESTAZIONE_INDIRIZZO": ""}) == "x-real-ip"
    scelta = intestazione_da_ambiente({"INTESTAZIONE_INDIRIZZO": "CF-Connecting-IP"})
    assert scelta == "cf-connecting-ip"
    with pytest.raises(RuntimeError, match="INTESTAZIONE_INDIRIZZO"):
        intestazione_da_ambiente({"INTESTAZIONE_INDIRIZZO": "x-forwarded-for"})


def test_nome_del_client() -> None:
    assert nome_pulito("  Claude\n\u202e Code ") == "Claude Code"
    assert nome_pulito(None) == nome_pulito("\n") == NOME_SCONOSCIUTO
    assert len(nome_pulito("x" * 500)) == LUNGHEZZA_NOME


def test_strumenti_descritti_e_annotati() -> None:
    strumenti = {s.name: s for s in elenco_strumenti(con_scontrini=True)}
    assert set(strumenti) == set(TITOLI)
    for nome, strumento in strumenti.items():
        assert strumento.annotations is not None
        assert strumento.annotations.read_only_hint is (nome != "registra_scontrino")
        assert strumento.input_schema["type"] == "object"
        assert strumento.input_schema["additionalProperties"] is False
        assert "user_id" not in str(strumento.input_schema)
        assert "cerca_nei_volantini" not in strumento.model_dump_json()
    assert "registra_scontrino" not in {s.name for s in elenco_strumenti(con_scontrini=False)}


def test_testo_dell_uso() -> None:
    assert testi.testo_uso(ADESSO, None, 0) == "dal 26/12/2026 · mai usato"
    assert testi.testo_uso(ADESSO, ADESSO, 1).endswith("1 richiesta · ultima il 26/12/2026")
