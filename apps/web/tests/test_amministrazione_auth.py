"""API di amministrazione di Supabase Auth (mock `httpx2-pytest`, nessuna rete)."""

import uuid

import httpx2
import pytest
from spesometro_web.supabase_auth import AmministrazioneAuth, ErroreAuth, UtenteAuth

BASE = "https://prog.supabase.co"
CHIAVE = "sb_secret_non-deve-uscire"
UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
URL = f"{BASE}/auth/v1/admin/users/{UID}"


def _auth() -> AmministrazioneAuth:
    return AmministrazioneAuth(BASE, CHIAVE)


async def test_legge_email_e_ultimo_accesso(httpx2_mock) -> None:
    httpx2_mock.add_response(
        method="GET",
        url=URL,
        match_headers={"apikey": CHIAVE},
        json={"id": str(UID), "email": "a@b.it", "last_sign_in_at": "2026-12-29T10:00:00Z"},
    )

    assert await _auth().leggi(UID) == UtenteAuth("a@b.it", "2026-12-29T10:00:00Z")


async def test_un_utente_assente_si_legge_none_e_si_elimina_senza_errore(httpx2_mock) -> None:
    httpx2_mock.add_response(method="GET", url=URL, status_code=404)
    httpx2_mock.add_response(method="DELETE", url=URL, status_code=404)

    assert await _auth().leggi(UID) is None
    await _auth().elimina(UID)


@pytest.mark.parametrize("stato", [401, 403, 429, 500])
@pytest.mark.parametrize("operazione", ["leggi", "elimina"])
async def test_ogni_altro_stato_e_un_errore_senza_chiave(
    httpx2_mock, stato: int, operazione: str
) -> None:
    httpx2_mock.add_response(status_code=stato, json={"msg": "a@b.it"})

    with pytest.raises(ErroreAuth) as errore:
        await getattr(_auth(), operazione)(UID)

    assert str(errore.value) == f"HTTP {stato}"


async def test_la_rete_giu_e_una_forma_inattesa_sono_errori(httpx2_mock) -> None:
    httpx2_mock.add_exception(httpx2.ConnectError("giù"))
    httpx2_mock.add_response(json=["x"])

    for _ in range(2):
        with pytest.raises(ErroreAuth):
            await _auth().leggi(UID)
