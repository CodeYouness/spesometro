"""Client di Supabase Auth: accesso con password e amministrazione via `httpx2`, nessun SDK.

Dalla risposta si leggono solo identificativo ed email: access e refresh token
non vengono conservati né scritti nei log (nemmeno il corpo della risposta).
"""

import logging
import uuid
from dataclasses import dataclass

import httpx2

from spesometro_web.esiti import CredenzialiErrate, ServizioNonDisponibile

log = logging.getLogger(__name__)

TIMEOUT_SECONDI = 10.0
STATO_TROPPE_RICHIESTE = 429
STATO_ASSENTE = 404


@dataclass(frozen=True)
class Identita:
    user_id: uuid.UUID
    email: str


class ClienteSupabaseAuth:
    def __init__(self, url: str, chiave_pubblicabile: str) -> None:
        self._endpoint = f"{url.rstrip('/')}/auth/v1/token"
        self._chiave = chiave_pubblicabile

    async def accedi_con_password(
        self, email: str, password: str
    ) -> Identita | CredenzialiErrate | ServizioNonDisponibile:
        try:
            async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDI) as client:
                risposta = await client.post(
                    self._endpoint,
                    params={"grant_type": "password"},
                    headers={"apikey": self._chiave},
                    json={"email": email, "password": password},
                )
        except httpx2.RequestError as errore:  # include i timeout
            log.warning("Supabase Auth non raggiungibile: %s", type(errore).__name__)
            return ServizioNonDisponibile()

        stato = risposta.status_code
        if stato >= 500 or stato == STATO_TROPPE_RICHIESTE:
            log.warning("Supabase Auth ha risposto %s", stato)
            return ServizioNonDisponibile()
        if stato >= 400:
            return CredenzialiErrate()
        return _identita(risposta)


def _identita(risposta: httpx2.Response) -> Identita | ServizioNonDisponibile:
    try:
        utente = risposta.json()["user"]
        return Identita(user_id=uuid.UUID(utente["id"]), email=str(utente["email"]))
    except (ValueError, KeyError, TypeError):
        log.warning("Risposta di Supabase Auth in forma inattesa (stato %s)", risposta.status_code)
        return ServizioNonDisponibile()


class ErroreAuth(Exception):
    """L'API di amministrazione non ha risposto, o non come ci si aspetta."""


@dataclass(frozen=True, slots=True)
class UtenteAuth:
    email: str
    ultimo_accesso: str | None  # come lo scrive Supabase, ISO 8601


class AmministrazioneAuth:
    """Lettura ed eliminazione di un utente con la chiave segreta: solo dal server. Come per lo
    Storage la chiave va nella sola intestazione `apikey`, e mai in log o messaggi."""

    def __init__(self, url: str, chiave_segreta: str) -> None:
        self._utenti = f"{url.rstrip('/')}/auth/v1/admin/users"
        self._chiave = chiave_segreta

    async def leggi(self, user_id: uuid.UUID) -> UtenteAuth | None:
        """`None` se l'utente non c'è."""
        risposta = await self._richiesta("GET", user_id)
        if risposta is None:
            return None
        try:
            utente = risposta.json()
            return UtenteAuth(str(utente["email"]), utente.get("last_sign_in_at"))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ErroreAuth("risposta in forma inattesa") from None

    async def elimina(self, user_id: uuid.UUID) -> None:
        """Un utente che non c'è già più non è un errore."""
        await self._richiesta("DELETE", user_id)

    async def _richiesta(self, metodo: str, user_id: uuid.UUID) -> httpx2.Response | None:
        try:
            async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDI) as client:
                risposta = await client.request(
                    metodo, f"{self._utenti}/{user_id}", headers={"apikey": self._chiave}
                )
        except httpx2.RequestError as errore:  # include i timeout
            raise ErroreAuth(type(errore).__name__) from None
        if risposta.status_code == STATO_ASSENTE:
            return None
        if not risposta.is_success:
            raise ErroreAuth(f"HTTP {risposta.status_code}")
        return risposta
