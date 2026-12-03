"""Client dello Storage Supabase (bucket privati `receipts` e `flyers`) via `httpx2`, nessun SDK.

La chiave segreta va solo nell'intestazione `apikey` (non è un JWT: niente `Authorization`)
e non compare mai in log, messaggi d'errore o `repr`. Il client non produce URL pubblici
né firmati: gli oggetti escono dal bucket solo come byte, verso il server.
"""

import logging
from typing import Protocol

import httpx2

log = logging.getLogger(__name__)

BUCKET = "receipts"
# Pagine e PDF dei volantini (spec del salvataggio dei volantini): un client per bucket.
BUCKET_VOLANTINI = "flyers"
TIMEOUT_SECONDI = 30.0


class ErroreStorage(Exception):
    """Storage non raggiungibile, timeout, 5xx o risposta inattesa: per il `Job` è passeggero."""


class Storage(Protocol):
    """La giuntura: il client reale e `StorageFinto` la rispettano entrambi."""

    async def carica(self, percorso: str, contenuto: bytes, content_type: str) -> None: ...

    async def scarica(self, percorso: str) -> bytes: ...

    async def elimina(self, percorso: str) -> None: ...


class ClienteSupabaseStorage:
    def __init__(self, url: str, chiave_segreta: str, *, bucket: str = BUCKET) -> None:
        self._url = url.rstrip("/")
        self._bucket = bucket
        self._oggetti = f"{self._url}/storage/v1/object"
        self._chiave = chiave_segreta

    def __repr__(self) -> str:
        return f"ClienteSupabaseStorage(url={self._url!r}, bucket={self._bucket!r})"

    async def carica(self, percorso: str, contenuto: bytes, content_type: str) -> None:
        await self._richiesta(
            "carica",
            "POST",
            f"{self._oggetti}/{self._bucket}/{percorso}",
            # `x-upsert`: un `Job` ripetuto riscrive lo stesso percorso invece di fallire (409).
            headers={"Content-Type": content_type, "x-upsert": "true"},
            content=contenuto,
        )

    async def scarica(self, percorso: str) -> bytes:
        risposta = await self._richiesta(
            "scarica", "GET", f"{self._oggetti}/authenticated/{self._bucket}/{percorso}"
        )
        return risposta.content

    async def elimina(self, percorso: str) -> None:
        """Un oggetto già assente non è un errore: Storage risponde 200 con la lista vuota."""
        await self._richiesta(
            "elimina", "DELETE", f"{self._oggetti}/{self._bucket}", json={"prefixes": [percorso]}
        )

    async def _richiesta(
        self, operazione: str, metodo: str, url: str, *, headers: dict[str, str] | None = None, **kw
    ) -> httpx2.Response:
        try:
            async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDI) as client:
                risposta = await client.request(
                    metodo, url, headers={"apikey": self._chiave, **(headers or {})}, **kw
                )
        except httpx2.RequestError as errore:  # include i timeout
            nome = type(errore).__name__
            log.warning("Storage non raggiungibile (%s): %s", operazione, nome)
            raise ErroreStorage(f"Storage: {operazione} non riuscita ({nome})") from None
        if not risposta.is_success:
            log.warning("Storage ha risposto %s (%s)", risposta.status_code, operazione)
            raise ErroreStorage(f"Storage: {operazione} non riuscita (HTTP {risposta.status_code})")
        return risposta


class StorageFinto:
    """Storage in memoria, per i test di `apps/web` e `apps/api`. Nessuna rete.

    `oggetti` (percorso → byte) dice ai test quali oggetti esistono e con quali byte.
    """

    def __init__(self) -> None:
        self.oggetti: dict[str, bytes] = {}

    async def carica(self, percorso: str, contenuto: bytes, content_type: str) -> None:
        self.oggetti[percorso] = contenuto

    async def scarica(self, percorso: str) -> bytes:
        try:
            return self.oggetti[percorso]
        except KeyError:
            raise ErroreStorage("Storage: scarica non riuscita (oggetto assente)") from None

    async def elimina(self, percorso: str) -> None:
        self.oggetti.pop(percorso, None)
