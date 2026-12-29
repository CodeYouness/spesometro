"""Il server MCP dentro l'app FastAPI (ADR 0038).

`Connettore.monta` registra i percorsi sull'app prima di NiceGUI, che occupa «/»; `acceso` va
tenuto aperto nel ciclo di vita dell'app. L'app Starlette dell'SDK si ricrea a ogni avvio (il suo
gestore di sessioni si può accendere una volta sola) e riceve le richieste intere, coi suoi
middleware di autenticazione.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.routes import build_metadata, cors_middleware
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from mcp.shared.auth import OAuthMetadata
from mcp_types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
)
from pydantic import AnyHttpUrl
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.connettore import segna_uso
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from spesometro_web.connettore.indirizzi import PERCORSO_MCP, IndirizzoConnettore
from spesometro_web.connettore.oauth import AccessoAlConnettore, AccessoMcp
from spesometro_web.connettore.registrazioni import (
    PERCORSO_REGISTRAZIONE,
    LimiteRegistrazioni,
)
from spesometro_web.connettore.strumenti import ISTRUZIONI, Chiamante, StrumentiMcp
from spesometro_web.orologio import Orologio

log = logging.getLogger(__name__)

PERCORSO_METADATI = "/.well-known/oauth-authorization-server"
PERCORSI = (
    PERCORSO_MCP,
    PERCORSO_METADATI,
    f"/.well-known/oauth-protected-resource{PERCORSO_MCP}",
    "/authorize",
    "/token",
    PERCORSO_REGISTRAZIONE,
    "/revoke",
)
# Uno scontrino da 150 righe sta largo in 256 KB; l'SDK ne accetterebbe 4 MB.
CORPO_MASSIMO_BYTE = 256 * 1024


def monta_spento(app: FastAPI) -> None:
    """Senza connettore i suoi percorsi danno 404: un client deve capire che non c'è, invece di
    essere mandato alla pagina di accesso."""

    assente = JSONResponse({"errore": "non attivo"}, status_code=404)
    for percorso in PERCORSI:
        # Una risposta è già un'app ASGI: vale per ogni metodo.
        app.router.routes.append(Route(percorso, endpoint=assente, include_in_schema=False))


class Connettore:
    def __init__(
        self,
        *,
        session_factory: FabbricaSessioni,
        indirizzo: IndirizzoConnettore,
        segreto: str,
        orologio: Orologio,
        caricamento_acceso: bool,
    ) -> None:
        self.indirizzo = indirizzo
        self.accesso = AccessoMcp(
            session_factory=session_factory,
            indirizzo=indirizzo,
            segreto=segreto,
            orologio=orologio,
        )
        self._session_factory = session_factory
        self._orologio = orologio
        self._strumenti = StrumentiMcp(
            session_factory=session_factory,
            indirizzo=indirizzo,
            orologio=orologio,
            caricamento_acceso=caricamento_acceso,
        )
        self._registrazioni = LimiteRegistrazioni(orologio)
        self._app: ASGIApp | None = None

    # --- Montaggio ------------------------------------------------------------------------

    def monta(self, app: FastAPI) -> None:
        for percorso in PERCORSI:
            app.router.routes.append(Route(percorso, endpoint=self, include_in_schema=False))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._app is None:
            await JSONResponse({"errore": "non pronto"}, status_code=503)(scope, receive, send)
            return
        await self._app(scope, receive, send)

    @asynccontextmanager
    async def acceso(self) -> AsyncIterator[None]:
        server, app = self._crea()
        async with server.session_manager.run():
            # Il limite dell'SDK vale solo per `/mcp`: `/register` e `/token` sono senza login.
            self._app = self._registrazioni.avvolgi(
                RequestBodyLimitMiddleware(app, CORPO_MASSIMO_BYTE)
            )
            try:
                yield
            finally:
                self._app = None

    def _crea(self) -> tuple[Server, Starlette]:
        server = Server(
            "spesometro",
            title="Spesometro",
            instructions=ISTRUZIONI,
            website_url=self.indirizzo.base,
            on_list_tools=self._elenca,
            on_call_tool=self._chiama,
        )
        emittente = AnyHttpUrl(self.indirizzo.base)
        registrazione = ClientRegistrationOptions(enabled=True)
        revoca = RevocationOptions(enabled=True)
        app = server.streamable_http_app(
            streamable_http_path=PERCORSO_MCP,
            json_response=True,
            stateless_http=True,
            max_request_body_size=CORPO_MASSIMO_BYTE,
            transport_security=TransportSecuritySettings(
                allowed_hosts=[self.indirizzo.host], allowed_origins=[self.indirizzo.base]
            ),
            auth=AuthSettings(
                issuer_url=self.indirizzo.base,
                resource_server_url=self.indirizzo.risorsa,
                validate_token_resource=True,
                client_registration_options=registrazione,
                revocation_options=revoca,
            ),
            token_verifier=ProviderTokenVerifier(self.accesso),
            auth_server_provider=self.accesso,
        )
        # I metadati dell'SDK dichiarano anche i client con segreto: qui ci sono solo pubblici.
        metadati = build_metadata(emittente, None, registrazione, revoca)
        metadati.issuer = AuthSettings(
            issuer_url=self.indirizzo.base, resource_server_url=None
        ).issuer_url
        metadati.token_endpoint_auth_methods_supported = ["none"]
        metadati.revocation_endpoint_auth_methods_supported = ["none"]
        app.router.routes.insert(
            0,
            Route(
                PERCORSO_METADATI,
                endpoint=cors_middleware(_metadati(metadati), ["GET", "OPTIONS"]),
                methods=["GET", "OPTIONS"],
            ),
        )
        return server, app

    # --- Protocollo -----------------------------------------------------------------------

    async def _elenca(
        self, ctx: ServerRequestContext, params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=self._strumenti.elenco())

    async def _chiama(
        self, ctx: ServerRequestContext, params: CallToolRequestParams
    ) -> CallToolResult:
        accesso = get_access_token()
        if not isinstance(accesso, AccessoAlConnettore):
            raise PermissionError("chiamata senza accesso")  # il middleware l'ha già respinta
        esito = await self._strumenti.chiama(
            Chiamante(accesso.user_id, accesso.nome_client), params.name, params.arguments
        )
        await self._segna_uso(accesso)
        return esito

    async def _segna_uso(self, accesso: AccessoAlConnettore) -> None:
        """L'uso è una statistica: se non si scrive, la risposta arriva lo stesso."""
        try:
            await segna_uso(self._session_factory, accesso.collegamento, adesso=self._orologio())
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Uso del connettore non segnato: %s", type(errore).__name__)


def _metadati(metadati: OAuthMetadata):
    corpo = metadati.model_dump(mode="json", exclude_none=True)

    def rispondi(request: Request) -> Response:
        return JSONResponse(corpo, headers={"Cache-Control": "public, max-age=3600"})

    return rispondi
