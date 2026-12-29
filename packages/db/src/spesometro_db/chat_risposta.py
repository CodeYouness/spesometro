"""Il ciclo della risposta della chat (ADR 0031), senza UI: lo usano la pagina `/chat` e
l'eval della chat. I tool stanno in `chat_strumenti`.

`rispondi`: prompt di sistema con la data italiana, ultimi `MESSAGGI_IN_MEMORIA` messaggi della
conversazione aperta, domanda redatta (ADR 0007); al più `GIRI_DI_TOOL_MASSIMI` giri di tool in
sequenza, poi la risposta senza tool. Si salvano solo domanda e risposta finale, con fonti,
token e costo di tutte le chiamate (chat ed embedding della domanda). Un errore del servizio
(rete, 429 dopo i retry, risposta vuota) salva la domanda e il messaggio d'errore fisso, col
costo delle chiamate già fatte; una risposta tagliata dal limite di token, un messaggio suo.
`CancelledError` sale sempre, senza salvare.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from spesometro_core.chat import (
    GIRI_DI_TOOL_MASSIMI,
    LUNGHEZZA_MASSIMA_DOMANDA,
    MESSAGGI_IN_MEMORIA,
    MESSAGGIO_ERRORE,
    MESSAGGIO_TRONCATA,
    Fonte,
    fonti_in_json,
    in_json,
    prompt_di_sistema,
    unisci_fonti,
)
from spesometro_core.enumerazioni import RuoloChat
from spesometro_core.guardrail import (
    DOMANDA_IN_CHAT,
    Limiti,
    Rifiutato,
    ammissione,
    messaggio_rifiuto,
)
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.chat import (
    MessaggioChat,
    ProviderChat,
    RispostaChat,
)
from spesometro_core.provider.listino import costo_usd
from spesometro_core.redazione import redigi

from spesometro_db.chat import (
    MessaggioSalvato,
    Risposta,
    apri_conversazione,
    memoria_per_il_modello,
    messaggi_aperti,
    salva_scambio,
)
from spesometro_db.chat_strumenti import EsitoTool, StrumentiChat
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.guardrail import consumo, segnala_rifiuto

__all__ = ["StrumentiChat", "rispondi"]

log = logging.getLogger(__name__)

# --- Ammissione (ticket 07, limiti della chat) ---------------------------------------------


async def controlla_ammissione_chat(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    adesso: datetime,
    demo: bool,
    limiti: Limiti,
) -> str | None:
    """Il messaggio di rifiuto della domanda, o `None` se è ammessa (ADR 0030, 0031).

    Regola pura `ammissione` con la richiesta «domanda in chat»: tetti di spesa del giorno
    italiano (`Job` più messaggi della chat), poi le domande del giorno (`DOMANDE_GIORNO`, per
    la demo `QUOTA_DEMO_DOMANDE`); non conta nei caricamenti né nei `Job` della demo.
    `log.warning` al primo rifiuto del giorno per tetto, come gli altri ingressi.
    """
    async with session_factory() as session:
        letto = await consumo(session, user_id=user_id, adesso=adesso)
    esito = ammissione(letto, DOMANDA_IN_CHAT, demo=demo, limiti=limiti)
    if isinstance(esito, Rifiutato):
        segnala_rifiuto(esito, user_id=user_id, adesso=adesso)
        return messaggio_rifiuto(esito)
    return None


# --- Ciclo della risposta ---------------------------------------------------------------------


class DomandaNonValida(ValueError):
    """Domanda vuota o più lunga di `LUNGHEZZA_MASSIMA_DOMANDA`: non si salva nulla."""


@dataclass(frozen=True, slots=True)
class Rifiutata:
    """Domanda rifiutata dai limiti (ticket 07): nessun modello chiamato, nulla salvato."""

    messaggio: str


@dataclass(frozen=True, slots=True)
class Risposto:
    domanda: MessaggioSalvato
    risposta: MessaggioSalvato
    costo_usd: Decimal
    tool_chiamati: tuple[str, ...]
    tempo_s: float


@dataclass(slots=True)
class _Conti:
    token_ingresso: int = 0
    token_uscita: int = 0
    costo_usd: Decimal = Decimal(0)
    modello: str | None = None

    def aggiungi(self, risposta: RispostaChat) -> None:
        self.token_ingresso += risposta.token_ingresso
        self.token_uscita += risposta.token_uscita
        self.costo_usd += costo_usd(
            risposta.modello, risposta.token_ingresso, risposta.token_uscita
        )
        self.modello = risposta.modello


def _in_memoria(messaggio: MessaggioSalvato) -> MessaggioChat:
    ruolo = "utente" if messaggio.ruolo is RuoloChat.UTENTE else "assistente"
    return MessaggioChat(ruolo, messaggio.testo)


def redigi_domanda(domanda: str) -> str:
    """La domanda ripulita e redatta (ADR 0007: PAN, codice fiscale, codici fedeltà); vuota o
    troppo lunga → `DomandaNonValida`."""
    pulita = domanda.strip()
    if not pulita or len(pulita) > LUNGHEZZA_MASSIMA_DOMANDA:
        raise DomandaNonValida(f"la domanda va da 1 a {LUNGHEZZA_MASSIMA_DOMANDA} caratteri")
    redatta = redigi(pulita).dati
    assert isinstance(redatta, str)
    return redatta


async def rispondi(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    domanda: str,
    provider: ProviderChat,
    strumenti: StrumentiChat,
    orologio: Callable[[], datetime],
    oggi: date,
    limiti: Limiti,
    demo: bool = False,
) -> Risposto | Rifiutata:
    """Risponde a `domanda` nella conversazione aperta dell'utente e salva lo scambio. Prima
    del modello i limiti (`controlla_ammissione_chat`; `demo`: l'utente è l'account demo): una
    domanda rifiutata non chiama il modello e non si salva."""
    testo_domanda = redigi_domanda(domanda)
    rifiuto = await controlla_ammissione_chat(
        session_factory, user_id=user_id, adesso=orologio(), demo=demo, limiti=limiti
    )
    if rifiuto is not None:
        return Rifiutata(rifiuto)
    domanda_il = orologio()
    inizio = time.monotonic()
    async with session_factory() as session:
        storia = memoria_per_il_modello(
            await messaggi_aperti(session, user_id=user_id), MESSAGGI_IN_MEMORIA
        )
    messaggi = [
        MessaggioChat("sistema", prompt_di_sistema(oggi)),
        *(_in_memoria(m) for m in storia),
        MessaggioChat("utente", testo_domanda),
    ]
    conti = _Conti()
    fonti: list[Fonte] = []
    chiamati: list[str] = []
    testo: str | None = None
    messaggio_errore = MESSAGGIO_ERRORE
    try:
        definizioni = strumenti.definizioni()
        for giro in range(GIRI_DI_TOOL_MASSIMI + 1):
            # All'ultimo giro nessun tool: il modello deve rispondere con quello che ha.
            tools = definizioni if giro < GIRI_DI_TOOL_MASSIMI else []
            risposta = await provider.conversa(messaggi, tools)
            conti.aggiungi(risposta)
            if risposta.motivo_arresto is MotivoArresto.TRONCATA:
                raise RispostaTroncata
            if not risposta.chiamate_tool or not tools:
                testo = risposta.testo.strip()
                break
            messaggi.append(
                MessaggioChat("assistente", risposta.testo, chiamate_tool=risposta.chiamate_tool)
            )
            for chiamata in risposta.chiamate_tool:
                chiamati.append(chiamata.nome)
                esito = await _esegui_tool(strumenti, chiamata.nome, chiamata.argomenti)
                conti.costo_usd += esito.costo_usd
                conti.token_ingresso += esito.token
                fonti.extend(esito.fonti)
                messaggi.append(
                    MessaggioChat(
                        "tool", esito.testo, tool_call_id=chiamata.id, nome_tool=chiamata.nome
                    )
                )
        if not testo:
            raise RispostaVuota
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        # Solo il tipo: il messaggio potrebbe portare dati dell'utente.
        log.warning("Chat: risposta non riuscita (%s)", type(errore).__name__)
        testo = None
        if isinstance(errore, RispostaTroncata):
            messaggio_errore = MESSAGGIO_TRONCATA
    errore = testo is None
    da_salvare = Risposta(
        testo=messaggio_errore if testo is None else testo,
        fonti=None if errore else fonti_in_json(unisci_fonti(fonti)),
        errore=errore,
        token_ingresso=conti.token_ingresso,
        token_uscita=conti.token_uscita,
        costo_usd=conti.costo_usd,
        modello=conti.modello,
        creata_il=orologio(),
    )
    async with session_factory() as session, session.begin():
        conversation_id = await apri_conversazione(session, user_id=user_id)
        id_domanda, id_risposta = await salva_scambio(
            session,
            user_id=user_id,
            conversation_id=conversation_id,
            domanda=testo_domanda,
            domanda_il=domanda_il,
            risposta=da_salvare,
        )
    return Risposto(
        domanda=MessaggioSalvato(
            id_domanda, RuoloChat.UTENTE, testo_domanda, None, False, domanda_il
        ),
        risposta=MessaggioSalvato(
            id_risposta,
            RuoloChat.ASSISTENTE,
            da_salvare.testo,
            da_salvare.fonti,
            errore,
            da_salvare.creata_il,
            modello=da_salvare.modello,
            costo_usd=da_salvare.costo_usd,
        ),
        costo_usd=conti.costo_usd,
        tool_chiamati=tuple(chiamati),
        tempo_s=time.monotonic() - inizio,
    )


class RispostaVuota(Exception):
    """Il modello ha chiuso senza testo: per la chat è un errore del servizio."""


class RispostaTroncata(Exception):
    """Il modello si è fermato al limite di token: il testo o le tool call sono a metà."""


async def _esegui_tool(strumenti: StrumentiChat, nome: str, argomenti: str) -> EsitoTool:
    """Un tool che solleva non ferma la risposta: al modello torna un errore breve (solo il
    tipo). `CancelledError` sale."""
    try:
        return await strumenti.esegui(nome, argomenti)
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Chat: tool %s non riuscito (%s)", nome, type(errore).__name__)
        return EsitoTool(in_json({"errore": f"il tool {nome} non è riuscito a leggere i dati"}))
