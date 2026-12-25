"""Accesso OAuth 2.1 del connettore MCP (ADR 0038), sopra il login dell'app.

L'SDK `mcp` fa il protocollo (metadati, PKCE, forma delle risposte) e chiama `AccessoMcp`:
- registrazione: solo client pubblici, senza segreto, con indirizzi di ritorno ammessi;
- `/authorize`: mette da parte la richiesta e manda alla pagina `/collega`, dietro il login;
- il consenso (`approva`, dalla pagina, con l'utente della sessione) crea un codice monouso;
- `/token`: dal codice al `McpCollegamento`; il rinnovo ne fa avanzare la generazione.

Richieste e codici stanno in memoria: un riavvio li perde e il collegamento si ricomincia. Nei
log solo gli id dei collegamenti, mai token, codici o nomi.
"""

import logging
import re
import secrets
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from spesometro_core.gettoni import TipoGettone, autentico, chiave_dei_gettoni, componi, leggi
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.connettore import (
    DURATA_ACCESSO,
    Collegamento,
    client_mcp,
    crea_collegamento,
    leggi_collegamento,
    registra_client,
    ruota,
    scollega,
)

from spesometro_web.connettore.indirizzi import (
    LUNGHEZZA_RITORNO,
    MASSIMO_RITORNI,
    PERCORSO_CONSENSO,
    IndirizzoConnettore,
    ritorno_ammesso,
    ritorno_registrato,
)
from spesometro_web.connettore.limiti import FinestraScorrevole
from spesometro_web.orologio import Orologio

log = logging.getLogger(__name__)

DURATA_RICHIESTA = timedelta(minutes=10)
DURATA_CODICE = timedelta(minutes=5)
MASSIMO_RICHIESTE = 500
RICHIESTE_PER_CLIENT = 5
LUNGHEZZA_STATO = 2048
_SFIDA_S256 = re.compile(r"[A-Za-z0-9_-]{43}")
REGISTRAZIONI_L_ORA = 30
LUNGHEZZA_NOME = 80
NOME_SCONOSCIUTO = "Assistente senza nome"


class ClientRegistrato(OAuthClientInformationFull):
    """Il client come lo confronta l'SDK, con la porta dei ritorni locali ignorata."""

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        if redirect_uri is not None and ritorno_registrato(
            str(redirect_uri), [str(u) for u in self.redirect_uris or ()]
        ):
            return redirect_uri
        if redirect_uri is not None:
            raise InvalidRedirectUriError("Indirizzo di ritorno non registrato")
        return super().validate_redirect_uri(None)


class CodiceMcp(AuthorizationCode):
    user_id: uuid.UUID


class RinnovoMcp(RefreshToken):
    collegamento: uuid.UUID
    generazione: int


class AccessoAlConnettore(AccessToken):
    """Il token verificato di una chiamata: da qui, e solo da qui, l'utente dei tool."""

    user_id: uuid.UUID
    collegamento: uuid.UUID
    nome_client: str


@dataclass(frozen=True, slots=True)
class RichiestaDiConsenso:
    client_id: str
    nome_client: str
    ritorno: str
    parametri: AuthorizationParams
    scade_il: datetime


def nome_pulito(nome: str | None) -> str:
    """Il nome dichiarato dal client: una riga, solo caratteri stampabili, lunghezza limitata."""
    testo = " ".join("".join(c if c.isprintable() else " " for c in nome or "").split())
    return testo[:LUNGHEZZA_NOME] or NOME_SCONOSCIUTO


class AccessoMcp(OAuthAuthorizationServerProvider[CodiceMcp, RinnovoMcp, AccessoAlConnettore]):
    def __init__(
        self,
        *,
        session_factory: FabbricaSessioni,
        indirizzo: IndirizzoConnettore,
        segreto: str,
        orologio: Orologio,
    ) -> None:
        self._session_factory = session_factory
        self._indirizzo = indirizzo
        self._chiave = chiave_dei_gettoni(segreto)
        self._orologio = orologio
        self._richieste: OrderedDict[str, RichiestaDiConsenso] = OrderedDict()
        self._codici: dict[str, CodiceMcp] = {}
        self._registrazioni: FinestraScorrevole[str] = FinestraScorrevole(
            REGISTRAZIONI_L_ORA, timedelta(hours=1)
        )

    # --- Registrazione --------------------------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        client = await client_mcp(self._session_factory, client_id)
        if client is None:
            return None
        return ClientRegistrato(
            client_id=client.id,
            client_name=client.nome,
            redirect_uris=[AnyUrl(u) for u in client.redirect_uris],
            token_endpoint_auth_method="none",
        )

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        ritorni = [str(u) for u in client_info.redirect_uris or ()]
        if not 1 <= len(ritorni) <= MASSIMO_RITORNI or not all(map(ritorno_ammesso, ritorni)):
            raise RegistrationError("invalid_redirect_uri", "Indirizzo di ritorno non ammesso")
        if not self._registrazioni.ammetti("tutti", self._orologio()):
            raise RegistrationError(
                "invalid_client_metadata", "Troppe registrazioni: riprova tra un'ora"
            )
        # Solo client pubblici (PKCE): il segreto che l'SDK ha appena creato non si salva né si
        # restituisce (RFC 7591 §3.2.1 permette di sostituire i valori chiesti).
        client_info.client_secret = None
        client_info.client_secret_expires_at = None
        client_info.token_endpoint_auth_method = "none"
        client_info.client_name = nome_pulito(client_info.client_name)
        client_info.scope = None
        await registra_client(
            self._session_factory,
            client_id=client_info.client_id,
            nome=client_info.client_name,
            redirect_uris=ritorni,
        )

    # --- Consenso -------------------------------------------------------------------------

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Chi chiama non ha ancora un account: quello che resta in memoria ha un limite, e un
        client non può togliere il posto alle richieste degli altri."""
        self._controlla_risorsa(params.resource)
        if len(params.state or "") > LUNGHEZZA_STATO or len(str(params.redirect_uri)) > (
            LUNGHEZZA_RITORNO
        ):
            raise AuthorizeError("invalid_request", "Richiesta troppo lunga")
        if not _SFIDA_S256.fullmatch(params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge non valido")
        adesso = self._orologio()
        sue = [k for k, r in self._richieste.items() if r.client_id == client.client_id]
        for vecchia in sue[: len(sue) - RICHIESTE_PER_CLIENT + 1]:
            del self._richieste[vecchia]
        while self._richieste and (
            len(self._richieste) >= MASSIMO_RICHIESTE
            or next(iter(self._richieste.values())).scade_il <= adesso
        ):
            self._richieste.popitem(last=False)
        richiesta_id = secrets.token_urlsafe(32)
        self._richieste[richiesta_id] = RichiestaDiConsenso(
            client_id=client.client_id,
            nome_client=nome_pulito(client.client_name),
            ritorno=str(params.redirect_uri),
            parametri=params.model_copy(update={"scopes": None}),
            scade_il=adesso + DURATA_RICHIESTA,
        )
        return f"{self._indirizzo.base}{PERCORSO_CONSENSO}?richiesta={richiesta_id}"

    def _controlla_risorsa(self, risorsa: str | None) -> None:
        if risorsa is not None and risorsa.rstrip("/") != self._indirizzo.risorsa:
            raise AuthorizeError("invalid_target", "Risorsa sconosciuta")

    def richiesta(self, richiesta_id: str) -> RichiestaDiConsenso | None:
        """La richiesta ancora aperta, per la pagina di consenso; `None` se scaduta o usata."""
        trovata = self._richieste.get(richiesta_id)
        return None if trovata is None or trovata.scade_il <= self._orologio() else trovata

    def _chiudi(self, richiesta_id: str) -> RichiestaDiConsenso | None:
        trovata = self.richiesta(richiesta_id)
        self._richieste.pop(richiesta_id, None)
        return trovata

    def approva(self, richiesta_id: str, *, user_id: uuid.UUID) -> str | None:
        """Il consenso dell'utente della sessione: l'indirizzo di ritorno col codice monouso."""
        richiesta = self._chiudi(richiesta_id)
        if richiesta is None:
            return None
        adesso = self._orologio()
        self._codici = {k: c for k, c in self._codici.items() if c.expires_at > adesso.timestamp()}
        codice = secrets.token_urlsafe(32)
        parametri = richiesta.parametri
        self._codici[codice] = CodiceMcp(
            code=codice,
            scopes=[],
            expires_at=(adesso + DURATA_CODICE).timestamp(),
            client_id=richiesta.client_id,
            code_challenge=parametri.code_challenge,
            redirect_uri=parametri.redirect_uri,
            redirect_uri_provided_explicitly=parametri.redirect_uri_provided_explicitly,
            resource=self._indirizzo.risorsa,
            user_id=user_id,
        )
        return construct_redirect_uri(richiesta.ritorno, code=codice, state=parametri.state)

    def rifiuta(self, richiesta_id: str) -> str | None:
        richiesta = self._chiudi(richiesta_id)
        if richiesta is None:
            return None
        return construct_redirect_uri(
            richiesta.ritorno, error="access_denied", state=richiesta.parametri.state
        )

    # --- Token ----------------------------------------------------------------------------

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> CodiceMcp | None:
        codice = self._codici.get(authorization_code)
        if codice is None or codice.client_id != client.client_id:
            return None
        return codice if codice.expires_at > self._orologio().timestamp() else None

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: CodiceMcp
    ) -> OAuthToken:
        # Monouso: tolto prima di ogni attesa, così due scambi insieme non passano tutti e due.
        if self._codici.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "Codice già usato")
        nuovo = await crea_collegamento(
            self._session_factory,
            user_id=authorization_code.user_id,
            client_id=client.client_id,
            risorsa=self._indirizzo.risorsa,
            adesso=self._orologio(),
        )
        if nuovo is None:
            raise TokenError("invalid_grant", "Client non più registrato")
        log.info("Collegamento %s creato", nuovo.id)
        return self._gettoni(nuovo)

    def _gettoni(self, c: Collegamento) -> OAuthToken:
        def uno(tipo: TipoGettone) -> str:
            return componi(
                self._chiave, tipo, collegamento=c.id, generazione=c.generazione, sale=c.sale
            )

        restano = int((c.accesso_scade_il - self._orologio()).total_seconds())
        return OAuthToken(
            access_token=uno(TipoGettone.ACCESSO),
            refresh_token=uno(TipoGettone.RINNOVO),
            expires_in=max(1, min(restano, int(DURATA_ACCESSO.total_seconds()))),
        )

    async def _autentico(self, testo: str, tipo: TipoGettone) -> tuple[Collegamento, int] | None:
        gettone = leggi(testo, tipo)
        if gettone is None:
            return None
        collegamento = await leggi_collegamento(self._session_factory, gettone.collegamento)
        if collegamento is None or not autentico(gettone, self._chiave, collegamento.sale):
            return None
        return collegamento, gettone.generazione

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RinnovoMcp | None:
        trovato = await self._autentico(refresh_token, TipoGettone.RINNOVO)
        if trovato is None or trovato[0].client_id != client.client_id:
            return None
        collegamento, generazione = trovato
        # La scadenza e la generazione le decide `ruota`, col collegamento bloccato.
        return RinnovoMcp(
            token=refresh_token,
            client_id=client.client_id,
            scopes=[],
            resource=collegamento.risorsa,
            collegamento=collegamento.id,
            generazione=generazione,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RinnovoMcp, scopes: list[str]
    ) -> OAuthToken:
        ruotato = await ruota(
            self._session_factory,
            collegamento_id=refresh_token.collegamento,
            generazione=refresh_token.generazione,
            adesso=self._orologio(),
        )
        if ruotato is None:
            log.info("Collegamento %s: rinnovo non valido", refresh_token.collegamento)
            raise TokenError("invalid_grant", "Collegamento non più valido")
        return self._gettoni(ruotato)

    async def load_access_token(self, token: str) -> AccessoAlConnettore | None:
        trovato = await self._autentico(token, TipoGettone.ACCESSO)
        if trovato is None:
            return None
        collegamento, generazione = trovato
        if not collegamento.accesso_valido(generazione, self._orologio()):
            return None
        return AccessoAlConnettore(
            token=token,
            client_id=collegamento.client_id,
            scopes=[],
            resource=collegamento.risorsa,
            subject=str(collegamento.user_id),
            user_id=collegamento.user_id,
            collegamento=collegamento.id,
            nome_client=collegamento.nome_client,
        )

    async def revoke_token(self, token: AccessoAlConnettore | RinnovoMcp) -> None:
        collegamento = await leggi_collegamento(self._session_factory, token.collegamento)
        if collegamento is not None:
            await scollega(
                self._session_factory,
                user_id=collegamento.user_id,
                collegamento_id=collegamento.id,
            )
