"""Intestazioni di sicurezza sulle risposte dell'app, anche del connettore e di `/health` (S5-16).

Restano fuori i 413 e i 500 che FastAPI scrive prima dei middleware: testo, senza pagine.

Middleware ASGI: non tocca il corpo né le risposte a flusso. Una pagina che ha già la sua
versione più stretta la tiene (`/collega`, ADR 0038).
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

INTESTAZIONI = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": "same-origin",
}
# Un anno, solo per questo host: il resto del dominio non è di quest'app (ADR 0034).
HSTS = {"Strict-Transport-Security": "max-age=31536000"}


class IntestazioniSicure:
    def __init__(self, app: ASGIApp, *, solo_https: bool) -> None:
        self._app = app
        self._intestazioni = INTESTAZIONI | (HSTS if solo_https else {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def invia(messaggio: Message) -> None:
            if messaggio["type"] == "http.response.start":
                intestazioni = MutableHeaders(scope=messaggio)
                for nome, valore in self._intestazioni.items():
                    intestazioni.setdefault(nome, valore)
            await send(messaggio)

        await self._app(scope, receive, invia)
