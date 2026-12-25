"""Middleware di autenticazione (`BaseHTTPMiddleware` + `app.storage.user`).

La sessione scade 30 giorni dopo il login (istante salvato in sessione, nessuna lettura
del database): una sessione scaduta o senza istante valido viene svuotata e trattata come assente.
"""

from datetime import timedelta
from urllib.parse import quote

from nicegui import app
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.types import ASGIApp

from spesometro_web.connettore.indirizzi import PERCORSO_CONSENSO
from spesometro_web.orologio import Orologio
from spesometro_web.sessione import istante_login, sessione_presente

# Lista unica dei percorsi pubblici (aggiungere qui, ad es., il webhook Telegram).
PERCORSI_PUBBLICI = frozenset({"/login", "/health", "/privacy", "/favicon.ico"})
# Asset statici e socket.io di NiceGUI (`/_nicegui/...`, `/_nicegui_ws/...`) e il tema con i
# font (`/stile/...`, servono anche al login).
PREFISSI_PUBBLICI = ("/_nicegui", "/stile/")
DURATA_SESSIONE = timedelta(days=30)


def percorso_pubblico(percorso: str) -> bool:
    return percorso in PERCORSI_PUBBLICI or percorso.startswith(PREFISSI_PUBBLICI)


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app_: ASGIApp, *, orologio: Orologio) -> None:
        super().__init__(app_)
        self._orologio = orologio

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not request.url.path.startswith(PREFISSI_PUBBLICI):
            self._scarta_se_scaduta()
        if percorso_pubblico(request.url.path) or sessione_presente(app.storage.user):
            risposta = await call_next(request)
            if request.url.path == PERCORSO_CONSENSO:
                # Il consenso non si può nascondere dentro un'altra pagina (ADR 0038).
                risposta.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
                risposta.headers["X-Frame-Options"] = "DENY"
                risposta.headers["Referrer-Policy"] = "no-referrer"
            return risposta
        richiesto = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?redirect_to={quote(richiesto, safe='')}")

    def _scarta_se_scaduta(self) -> None:
        sessione = app.storage.user
        if not sessione_presente(sessione):
            return
        login = istante_login(sessione)
        if login is None or self._orologio() - login >= DURATA_SESSIONE:
            sessione.clear()
