"""Limite alle registrazioni dei client (ADR 0038): un involucro ASGI, perché l'SDK `mcp` non dà
la richiesta a chi registra.

Un tetto per tutti, largo, e uno per indirizzo. Il tetto comune si guarda per primo ma conta solo
le registrazioni ammesse: un indirizzo solo non può consumarlo.
"""

from datetime import timedelta

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from spesometro_web.finestra import FinestraScorrevole
from spesometro_web.indirizzo import indirizzo_del_chiamante
from spesometro_web.orologio import Orologio

PERCORSO_REGISTRAZIONE = "/register"
FINESTRA_REGISTRAZIONI = timedelta(hours=1)
REGISTRAZIONI_L_ORA = 300
REGISTRAZIONI_PER_INDIRIZZO = 5
_TUTTI = "tutti"


class LimiteRegistrazioni:
    def __init__(self, orologio: Orologio) -> None:
        self._orologio = orologio
        self._tutte: FinestraScorrevole[str] = FinestraScorrevole(
            REGISTRAZIONI_L_ORA, FINESTRA_REGISTRAZIONI
        )
        self._per_indirizzo: FinestraScorrevole[str] = FinestraScorrevole(
            REGISTRAZIONI_PER_INDIRIZZO, FINESTRA_REGISTRAZIONI
        )

    def _ammette(self, indirizzo: str) -> bool:
        adesso = self._orologio()
        return (
            not self._tutte.piena(_TUTTI, adesso)
            and (not indirizzo or self._per_indirizzo.ammetti(indirizzo, adesso))
            and self._tutte.ammetti(_TUTTI, adesso)
        )

    def avvolgi(self, app: ASGIApp) -> ASGIApp:
        async def limitata(scope: Scope, receive: Receive, send: Send) -> None:
            if (
                scope["type"] == "http"
                and scope["method"] == "POST"
                and scope["path"] == PERCORSO_REGISTRAZIONE
                and not self._ammette(indirizzo_del_chiamante(HTTPConnection(scope)))
            ):
                risposta = JSONResponse(
                    {
                        "error": "too_many_requests",
                        "error_description": "Troppe registrazioni: riprova tra un'ora",
                    },
                    status_code=429,
                    headers={"Retry-After": str(int(FINESTRA_REGISTRAZIONI.total_seconds()))},
                )
                await risposta(scope, receive, send)
                return
            await app(scope, receive, send)

        return limitata
