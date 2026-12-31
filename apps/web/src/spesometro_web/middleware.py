"""Middleware di autenticazione (`BaseHTTPMiddleware` + `app.storage.user`).

La sessione scade 30 giorni dopo il login (istante salvato in sessione): una
sessione scaduta o senza istante valido viene svuotata e trattata come assente. Con lo storage
vuoto e un id di sessione che il browser aveva già, la sessione si ricrea dall'archivio: è il caso
di un container nuovo dopo un deploy (ADR 0042). Una sessione in uso si ricontrolla al più una
volta al minuto (`controllo_sessioni`): se la riga non c'è più o il conto è bloccato si chiude,
con tutte le sue schede.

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

from spesometro_web.connettore.indirizzi import PERCORSO_CONSENSO
from spesometro_web.controllo_sessioni import ControlloSessioni, StatoSessione
from spesometro_web.orologio import Orologio
from spesometro_web.sessione import (
    DURATA_SESSIONE,
    apri_sessione,
    istante_login,
    sessione_presente,
)

# Lista unica dei percorsi pubblici (aggiungere qui, ad es., il webhook Telegram).
PERCORSI_PUBBLICI = frozenset({"/login", "/health", "/vivo", "/privacy", "/favicon.ico"})
# Asset statici e socket.io di NiceGUI (`/_nicegui/...`, `/_nicegui_ws/...`) e il tema con i
# font (`/stile/...`, servono anche al login).
PREFISSI_PUBBLICI = ("/_nicegui", "/stile/")
# Il nome predefinito del cookie di `SessionMiddleware` (Starlette), che NiceGUI non cambia.
COOKIE_DI_SESSIONE = "session"
TESTO_NON_DISPONIBILE = "Servizio non disponibile: riprova tra poco."
# La rotta di `ui.upload` (`nicegui/elements/upload.py`).
_INVIO_DI_FILE = re.compile(r"/_nicegui/client/[^/]+/upload/[^/]+")


def percorso_pubblico(percorso: str) -> bool:
    return percorso in PERCORSI_PUBBLICI or percorso.startswith(PREFISSI_PUBBLICI)


def invio_di_file(request: Request) -> bool:
    return request.method == "POST" and _INVIO_DI_FILE.fullmatch(request.scope["path"]) is not None


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app_: ASGIApp, *, orologio: Orologio, controllo: ControlloSessioni) -> None:
        super().__init__(app_)
        self._orologio = orologio
        self._controllo = controllo

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        riceve_file = invio_di_file(request)
        pubblico = percorso_pubblico(request.url.path) and not riceve_file
        if riceve_file or not request.url.path.startswith(PREFISSI_PUBBLICI):
            await self._scarta_se_scaduta(request)
            await self._ripristina(request)
            stato = await self._ricontrolla(request)
            if stato is StatoSessione.NON_DISPONIBILE and not pubblico:
                return PlainTextResponse(
                    TESTO_NON_DISPONIBILE, status_code=503, headers={"Retry-After": "60"}
                )
            if sessione_presente(app.storage.user):
                # Starlette rimanda il cookie solo se la sessione cambia: senza questa riga
                # scadrebbe contando dalla prima visita, non dall'ultima.
                request.session["id"] = request.session["id"]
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
            await self._controllo.chiudi(request.session["id"], sessione)

    async def _ripristina(self, request: Request) -> None:
        if sessione_presente(app.storage.user) or COOKIE_DI_SESSIONE not in request.cookies:
            return
        # `request.session` ha sempre un id: se è nato con questa richiesta (nessun cookie, o uno
        # che non è nostro) non può avere una riga, e il database non si legge.
        if request.session.modified:
            return
        aperta = await self._controllo.ripristina(request.session["id"])
        if aperta is not None and not sessione_presente(app.storage.user):
            apri_sessione(app.storage.user, aperta.user_id, aperta.email, aperta.login_at)

    async def _ricontrolla(self, request: Request) -> StatoSessione | None:
        sessione = app.storage.user
        if not sessione_presente(sessione):
            return None
        stato = await self._controllo.stato(request.session["id"])
        if stato is StatoSessione.CHIUSA:
            await self._controllo.chiudi(request.session["id"], sessione)
        return stato
