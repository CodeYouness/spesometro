"""Middleware di autenticazione (`BaseHTTPMiddleware` + `app.storage.user`).

La sessione scade 30 giorni dopo il login (istante salvato in sessione): una
sessione scaduta o senza istante valido viene svuotata e trattata come assente. Il database si
legge solo se lo storage è vuoto e il browser ha già un cookie: è il caso di un container nuovo
dopo un deploy, e la sessione si ricrea dall'archivio (ADR 0042).

L'invio di un file sta sotto il prefisso pubblico degli asset di NiceGUI ma vuole una sessione:
senza, 401 prima di leggere il corpo (ADR 0044). Non un redirect: a chiamare è il componente, non
una pagina.
"""

import re
from urllib.parse import quote

from nicegui import app
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp

from spesometro_web.archivio_sessioni import ArchivioSessioni
from spesometro_web.connettore.indirizzi import PERCORSO_CONSENSO
from spesometro_web.orologio import Orologio
from spesometro_web.sessione import (
    DURATA_SESSIONE,
    apri_sessione,
    istante_login,
    sessione_presente,
)

# Lista unica dei percorsi pubblici (aggiungere qui, ad es., il webhook Telegram).
PERCORSI_PUBBLICI = frozenset({"/login", "/health", "/privacy", "/favicon.ico"})
# Asset statici e socket.io di NiceGUI (`/_nicegui/...`, `/_nicegui_ws/...`) e il tema con i
# font (`/stile/...`, servono anche al login).
PREFISSI_PUBBLICI = ("/_nicegui", "/stile/")
# Il nome predefinito del cookie di `SessionMiddleware` (Starlette), che NiceGUI non cambia.
COOKIE_DI_SESSIONE = "session"
# La rotta di `ui.upload` (`nicegui/elements/upload.py`).
_INVIO_DI_FILE = re.compile(r"/_nicegui/client/[^/]+/upload/[^/]+")


def percorso_pubblico(percorso: str) -> bool:
    return percorso in PERCORSI_PUBBLICI or percorso.startswith(PREFISSI_PUBBLICI)


def invio_di_file(request: Request) -> bool:
    return request.method == "POST" and _INVIO_DI_FILE.fullmatch(request.scope["path"]) is not None


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app_: ASGIApp, *, orologio: Orologio, archivio: ArchivioSessioni) -> None:
        super().__init__(app_)
        self._orologio = orologio
        self._archivio = archivio

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        riceve_file = invio_di_file(request)
        if riceve_file or not request.url.path.startswith(PREFISSI_PUBBLICI):
            await self._scarta_se_scaduta(request)
            await self._ripristina(request)
            if sessione_presente(app.storage.user):
                # Starlette rimanda il cookie solo se la sessione cambia: senza questa riga
                # scadrebbe contando dalla prima visita, non dall'ultima.
                request.session["id"] = request.session["id"]
        pubblico = percorso_pubblico(request.url.path) and not riceve_file
        if pubblico or sessione_presente(app.storage.user):
            risposta = await call_next(request)
            if request.url.path == PERCORSO_CONSENSO:
                # Il consenso non si può nascondere dentro un'altra pagina (ADR 0038).
                risposta.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
                risposta.headers["X-Frame-Options"] = "DENY"
                risposta.headers["Referrer-Policy"] = "no-referrer"
            return risposta
        if riceve_file:
            return PlainTextResponse("Sessione assente o scaduta", status_code=401)
        richiesto = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?redirect_to={quote(richiesto, safe='')}")

    async def _scarta_se_scaduta(self, request: Request) -> None:
        sessione = app.storage.user
        if not sessione_presente(sessione):
            return
        login = istante_login(sessione)
        if login is None or self._orologio() - login >= DURATA_SESSIONE:
            sessione.clear()
            await self._archivio.elimina(request.session["id"])

    async def _ripristina(self, request: Request) -> None:
        # `request.session` ha sempre un id: solo il cookie dice se il browser era già venuto.
        if sessione_presente(app.storage.user) or COOKIE_DI_SESSIONE not in request.cookies:
            return
        aperta = await self._archivio.leggi(request.session["id"])
        if aperta is not None and not sessione_presente(app.storage.user):
            apri_sessione(app.storage.user, aperta.user_id, aperta.email, aperta.login_at)
