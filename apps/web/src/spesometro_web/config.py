"""Configurazione da variabili d'ambiente: l'app non parte se ne manca una."""

import logging
import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from spesometro_core.guardrail import LIMITI_DEFAULT, Limiti, limiti_da_ambiente
from spesometro_core.provider.base import Provider
from spesometro_core.provider.chat import ProviderChat
from spesometro_core.provider.mistral_provider import ProviderMistral
from spesometro_core.provider.selezione import (
    PROVIDER_CHAT_AMMESSI,
    PROVIDER_CHAT_PREDEFINITO,
    VARIABILE_PROVIDER_CHAT,
    ErroreConfigurazioneProvider,
    crea_provider,
    crea_provider_chat,
    crea_provider_testo,
)

from spesometro_web.connettore.indirizzi import IndirizzoConnettore, indirizzo_connettore
from spesometro_web.indirizzo import intestazione_indirizzo


@dataclass(frozen=True)
class Impostazioni:
    supabase_url: str
    supabase_chiave_pubblicabile: str
    database_url: str
    storage_secret: str
    # Chiave segreta (sb_secret_...): solo lato server, per lo Storage; mai nel browser.
    supabase_chiave_segreta: str
    # Il `Provider` di visione scelto con `VISION_PROVIDER` (ADR 0012), per il worker.
    provider: Provider = field(repr=False)
    # Il `Provider` di testo scelto con `TEXT_PROVIDER` (ADR 0021), per il matching nel worker.
    provider_testo: Provider = field(repr=False)
    # Kill switch dell'upload (`CARICAMENTO_SCONTRINI`): lo legge solo la pagina di
    # caricamento, mai il worker, così i `Job` già in coda proseguono.
    caricamento_acceso: bool = True
    # Kill switch del caricamento dei volantini (`CARICAMENTO_VOLANTINI`), indipendente da
    # quello degli scontrini: solo la pagina di caricamento lo legge.
    caricamento_volantini_acceso: bool = True
    # L'account demo (`DEMO_USER_ID`, facoltativa): ha la quota giornaliera dei lavori
    # (ADR 0030; la fascia di ADR 0028 non compare più dal 18/12). Il seed legge la stessa
    # variabile.
    demo_user_id: uuid.UUID | None = None
    # Embedding delle offerte (ADR 0031): sempre Mistral, con `MISTRAL_API_KEY`. Il modello della
    # chat da `CHAT_PROVIDER` (default `mistral`; `anthropic` = Haiku 5.5, precisazione dell'ADR
    # 0031). Senza `MISTRAL_API_KEY` tutti e due `None`: `/chat` dice «Chat non configurata»,
    # nessun embedding; l'app parte lo stesso.
    provider_chat: ProviderChat | None = field(default=None, repr=False)
    incorporatore: ProviderMistral | None = field(default=None, repr=False)
    # Titolare e contatto della pagina `/privacy` (`PRIVACY_TITOLARE`, `PRIVACY_CONTATTO`,
    # facoltative): fuori dal repo pubblico; senza, la pagina dice «da configurare».
    privacy_titolare: str | None = None
    privacy_contatto: str | None = None
    # Connettore MCP (ADR 0038): l'origine pubblica dell'app in `MCP_INDIRIZZO`, facoltativa. È
    # anche l'interruttore: senza, i percorsi del connettore non esistono.
    mcp_indirizzo: IndirizzoConnettore | None = None
    # Catalogo comune dei volantini (ADR 0039): l'account che li raccoglie, solo se
    # `CATALOGO_CONDIVISO=acceso`. Spento di default: si accende solo col via libera
    # descritto nell'ADR.
    catalogo_user_id: uuid.UUID | None = None
    # Tetto di spesa per utente, allarme globale e quote al giorno (ADR 0030, precisazione del
    # 29/12): tutte facoltative, coi default del codice.
    limiti: Limiti = LIMITI_DEFAULT

    @classmethod
    def da_ambiente(cls, ambiente: Mapping[str, str] | None = None) -> "Impostazioni":
        ambiente = os.environ if ambiente is None else ambiente

        def richiesta(nome: str) -> str:
            valore = ambiente.get(nome, "")
            if not valore:
                raise RuntimeError(f"Variabile d'ambiente mancante: {nome}")
            return valore

        _controlla_intestazione_indirizzo(ambiente)
        return cls(
            supabase_url=richiesta("SUPABASE_URL"),
            supabase_chiave_pubblicabile=richiesta("SUPABASE_PUBLISHABLE_KEY"),
            database_url=richiesta("DATABASE_URL"),
            storage_secret=richiesta("NICEGUI_STORAGE_SECRET"),
            supabase_chiave_segreta=richiesta("SUPABASE_SECRET_KEY"),
            provider=_provider(crea_provider, ambiente),
            provider_testo=_provider(crea_provider_testo, ambiente),
            caricamento_acceso=_interruttore(ambiente),
            caricamento_volantini_acceso=_interruttore(ambiente, VARIABILE_CARICAMENTO_VOLANTINI),
            demo_user_id=_demo_user_id(ambiente),
            incorporatore=_incorporatore(ambiente),
            provider_chat=_provider_chat(ambiente),
            privacy_titolare=ambiente.get("PRIVACY_TITOLARE", "").strip() or None,
            privacy_contatto=ambiente.get("PRIVACY_CONTATTO", "").strip() or None,
            mcp_indirizzo=_mcp_indirizzo(ambiente),
            catalogo_user_id=_catalogo_user_id(ambiente),
            limiti=_limiti(ambiente),
        )


VARIABILE_CARICAMENTO = "CARICAMENTO_SCONTRINI"
VARIABILE_CARICAMENTO_VOLANTINI = "CARICAMENTO_VOLANTINI"
_VALORI_INTERRUTTORE = {"acceso": True, "spento": False}


def _interruttore(
    ambiente: Mapping[str, str],
    variabile: str = VARIABILE_CARICAMENTO,
    *,
    predefinito: str = "acceso",
) -> bool:
    """`acceso` | `spento`; mancante o vuota vale `predefinito`, ogni altro valore ferma
    l'avvio."""
    valore = ambiente.get(variabile, "") or predefinito
    try:
        return _VALORI_INTERRUTTORE[valore]
    except KeyError:
        raise RuntimeError(
            f"Variabile d'ambiente {variabile} non valida: usa acceso oppure spento"
        ) from None


def _controlla_intestazione_indirizzo(ambiente: Mapping[str, str]) -> None:
    """La legge `indirizzo.py` a ogni richiesta: qui si ferma l'avvio se è sbagliata."""
    try:
        intestazione_indirizzo(ambiente)
    except ValueError as errore:
        raise RuntimeError(f"Variabile d'ambiente non valida: {errore}") from None


VARIABILE_DEMO = "DEMO_USER_ID"


VARIABILE_MCP_INDIRIZZO = "MCP_INDIRIZZO"
VARIABILE_CATALOGO = "CATALOGO_CONDIVISO"
VARIABILE_CATALOGO_UTENTE = "CATALOGO_USER_ID"


def _mcp_indirizzo(ambiente: Mapping[str, str]) -> IndirizzoConnettore | None:
    valore = ambiente.get(VARIABILE_MCP_INDIRIZZO, "").strip()
    if not valore:
        return None
    try:
        return indirizzo_connettore(valore)
    except ValueError as errore:
        raise RuntimeError(
            f"Variabile d'ambiente {VARIABILE_MCP_INDIRIZZO} non valida: {errore}"
        ) from None


def _catalogo_user_id(ambiente: Mapping[str, str]) -> uuid.UUID | None:
    """L'account del catalogo comune se è acceso; acceso senza account ferma l'avvio."""
    if not _interruttore(ambiente, VARIABILE_CATALOGO, predefinito="spento"):
        return None
    utente = _uuid_facoltativo(ambiente, VARIABILE_CATALOGO_UTENTE)
    if utente is None:
        raise RuntimeError(f"Variabile d'ambiente mancante: {VARIABILE_CATALOGO_UTENTE}")
    return utente


def _limiti(ambiente: Mapping[str, str]) -> Limiti:
    try:
        return limiti_da_ambiente(ambiente)
    except ValueError as errore:
        raise RuntimeError(f"Variabile d'ambiente non valida: {errore}") from None


def _demo_user_id(ambiente: Mapping[str, str]) -> uuid.UUID | None:
    return _uuid_facoltativo(ambiente, VARIABILE_DEMO)


def _uuid_facoltativo(ambiente: Mapping[str, str], variabile: str) -> uuid.UUID | None:
    """Mancante o vuota: `None`; un valore che non è un UUID ferma l'avvio."""
    # Spazi tolti come fa il comando `spesometro_db.demo`: stesso valore, stesso esito.
    valore = ambiente.get(variabile, "").strip()
    if not valore:
        return None
    try:
        return uuid.UUID(valore)
    except ValueError:
        raise RuntimeError(f"Variabile d'ambiente {variabile} non valida: serve un UUID") from None


def _provider[T](crea: Callable[[Mapping[str, str]], T], ambiente: Mapping[str, str]) -> T:
    """Il provider scelto; senza la sua chiave l'avvio si ferma nominando la variabile."""
    try:
        return crea(ambiente)
    except ErroreConfigurazioneProvider as errore:
        # Il messaggio nomina la variabile, mai il valore di una chiave.
        raise RuntimeError(str(errore)) from None


log = logging.getLogger(__name__)


def _incorporatore(ambiente: Mapping[str, str]) -> ProviderMistral | None:
    """Mistral per gli embedding se c'è `MISTRAL_API_KEY`; altrimenti `None` e un avviso nei
    log (il resto dell'app parte comunque)."""
    chiave = ambiente.get("MISTRAL_API_KEY", "").strip()
    if not chiave:
        log.warning("MISTRAL_API_KEY mancante: chat ed embedding delle offerte spenti")
        return None
    return ProviderMistral(chiave)


def _provider_chat(ambiente: Mapping[str, str]) -> ProviderChat | None:
    """Il modello della chat da `CHAT_PROVIDER`; `None` senza `MISTRAL_API_KEY`, perché la
    ricerca nei volantini usa gli embedding Mistral con qualunque modello. Valore sconosciuto o
    chiave del modello scelto mancante: l'avvio si ferma, come per `TEXT_PROVIDER`."""
    nome = ambiente.get(VARIABILE_PROVIDER_CHAT) or PROVIDER_CHAT_PREDEFINITO
    if nome not in PROVIDER_CHAT_AMMESSI:  # anche senza chiave Mistral: errore all'avvio
        ammessi = ", ".join(sorted(PROVIDER_CHAT_AMMESSI))
        raise RuntimeError(f"{VARIABILE_PROVIDER_CHAT}={nome!r} non è noto (ammessi: {ammessi})")
    if not ambiente.get("MISTRAL_API_KEY", "").strip():
        return None
    return _provider(crea_provider_chat, ambiente)
