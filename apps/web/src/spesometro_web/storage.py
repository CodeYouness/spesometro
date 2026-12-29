"""Client dello Storage Supabase (bucket privati `receipts` e `flyers`) via `httpx2`, nessun SDK.

La chiave segreta va solo nell'intestazione `apikey` (non è un JWT: niente `Authorization`)
e non compare mai in log, messaggi d'errore o `repr`. Il client non produce URL pubblici
né firmati: gli oggetti escono dal bucket solo come byte, verso il server.
"""

import logging
from dataclasses import dataclass
from typing import Protocol

import httpx2

log = logging.getLogger(__name__)

BUCKET = "receipts"
# Pagine e PDF dei volantini (spec del salvataggio dei volantini): un client per bucket.
BUCKET_VOLANTINI = "flyers"
TIMEOUT_SECONDI = 30.0
VOCI_PER_PAGINA = 100  # dell'elenco


class ErroreStorage(Exception):
    """Storage non raggiungibile, timeout, 5xx o risposta inattesa: per il `Job` è passeggero."""


@dataclass(frozen=True, slots=True)
class Elenco:
    """Una pagina di ciò che sta sotto un prefisso, coi percorsi interi. Un livello solo: di una
    cartella si vede il nome, non il contenuto."""

    file: tuple[str, ...]
    cartelle: tuple[str, ...]


class Storage(Protocol):
    """La giuntura: il client reale e `StorageFinto` la rispettano entrambi."""

    async def carica(self, percorso: str, contenuto: bytes, content_type: str) -> None: ...

    async def scarica(self, percorso: str) -> bytes: ...

    async def elimina(self, *percorsi: str) -> None: ...

    async def elenca(self, prefisso: str, *, da: int = 0) -> Elenco: ...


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

    async def elimina(self, *percorsi: str) -> None:
        """Percorsi interi, non prefissi. Uno già assente non è un errore: Storage risponde 200 con
        la lista di quelli tolti davvero."""
        await self._richiesta(
            "elimina",
            "DELETE",
            f"{self._oggetti}/{self._bucket}",
            json={"prefixes": list(percorsi)},
        )

    async def elenca(self, prefisso: str, *, da: int = 0) -> Elenco:
        """Le voci sotto `prefisso` (che finisce con `/`), a partire dalla `da`-esima."""
        risposta = await self._richiesta(
            "elenca",
            "POST",
            f"{self._url}/storage/v1/object/list/{self._bucket}",
            json={
                "prefix": prefisso,
                "limit": VOCI_PER_PAGINA,
                "offset": da,
                "sortBy": {"column": "name", "order": "asc"},
            },
        )
        try:
            # Una cartella non è un oggetto: nell'elenco non ha `id`.
            voci = [(f"{prefisso}{v['name']}", v["id"] is None) for v in risposta.json()]
        except (ValueError, KeyError, TypeError):
            log.warning("Storage: elenco in forma inattesa")
            raise ErroreStorage("Storage: elenca non riuscita (forma inattesa)") from None
        return Elenco(
            file=tuple(nome for nome, cartella in voci if not cartella),
            cartelle=tuple(f"{nome}/" for nome, cartella in voci if cartella),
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

    async def elimina(self, *percorsi: str) -> None:
        for percorso in percorsi:
            self.oggetti.pop(percorso, None)

    async def elenca(self, prefisso: str, *, da: int = 0) -> Elenco:
        voci = set()
        for percorso in self.oggetti:
            if percorso.startswith(prefisso):
                nome, barra, _ = percorso.removeprefix(prefisso).partition("/")
                voci.add(f"{prefisso}{nome}{barra}")
        pagina = sorted(voci)[da : da + VOCI_PER_PAGINA]
        return Elenco(
            file=tuple(v for v in pagina if not v.endswith("/")),
            cartelle=tuple(v for v in pagina if v.endswith("/")),
        )


async def conta_oggetti(storage: Storage, prefisso: str) -> int:
    """Quanti oggetti ci sono sotto `prefisso`, a ogni livello."""
    quanti = da = 0
    while True:
        pagina = await storage.elenca(prefisso, da=da)
        voci = len(pagina.file) + len(pagina.cartelle)
        quanti += len(pagina.file)
        for cartella in pagina.cartelle:
            quanti += await conta_oggetti(storage, cartella)
        if voci < VOCI_PER_PAGINA:
            return quanti
        da += voci


async def svuota(storage: Storage, prefisso: str) -> int:
    """Elimina tutto ciò che sta sotto `prefisso`; restituisce quanti oggetti.

    Rilegge sempre la prima pagina: avanzando mentre si cancella se ne salterebbero. Una pagina
    che non cambia dopo la cancellazione è un errore, non un giro senza fine.
    """
    if not prefisso.strip("/"):
        raise ValueError("Un prefisso vuoto svuoterebbe il bucket")
    tolti = 0
    precedente: Elenco | None = None
    while (pagina := await storage.elenca(prefisso)) != Elenco((), ()):
        if pagina == precedente:
            raise ErroreStorage("Storage: gli oggetti eliminati ci sono ancora")
        precedente = pagina
        for cartella in pagina.cartelle:
            tolti += await svuota(storage, cartella)
        if pagina.file:
            await storage.elimina(*pagina.file)
            tolti += len(pagina.file)
    return tolti
