"""Funzione di accesso unica: email, password e indirizzo del client -> `Esito`.

Le dipendenze arrivano dall'esterno, compreso lo stato del limite dei tentativi.
Qui non si scrive nel database: la sessione la salva la pagina (ADR 0042).
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from spesometro_web.esiti import (
    CredenzialiErrate,
    Esito,
    Riuscito,
    ServizioNonDisponibile,
    TentativoInCorso,
    TroppiTentativi,
)
from spesometro_web.limite import LimiteTentativi, Rifiuto
from spesometro_web.orologio import Orologio
from spesometro_web.supabase_auth import Identita

log = logging.getLogger(__name__)

type Ammesso = Callable[[uuid.UUID], Awaitable[bool]]
type Aspetta = Callable[[float], Awaitable[None]]


class ProviderAccesso(Protocol):
    async def accedi_con_password(self, email: str, password: str) -> Identita | Esito: ...


async def accedi(
    email: str,
    password: str,
    indirizzo: str,
    *,
    supabase: ProviderAccesso,
    ammesso: Ammesso,
    orologio: Orologio,
    limite: LimiteTentativi,
    aspetta: Aspetta = asyncio.sleep,
) -> Esito:
    """Un tentativo di accesso. Si conta prima di chiamare Supabase (`limite`); `aspetta` è
    l'attesa per le email con molti errori, iniettata dai test."""
    if limite.bloccato(indirizzo, email, orologio()):
        return TroppiTentativi()
    # `''`, non `None`: gli input di NiceGUI 4.0 svuotati valgono stringa vuota.
    if not email or not password:
        return CredenzialiErrate()
    posto = limite.prenota(indirizzo, email, orologio())
    match posto:
        case Rifiuto.TROPPI:
            return TroppiTentativi()
        case Rifiuto.IN_CORSO:
            return TentativoInCorso()
    try:
        if posto.attesa_s:
            await aspetta(posto.attesa_s)
        if not limite.inizia(posto):
            return TentativoInCorso()
        esito = await _verifica(email, password, supabase=supabase, ammesso=ammesso)
        # Il posto torna solo qui: un errore imprevisto o un annullamento lo lasciano contato.
        if isinstance(esito, Riuscito):
            limite.riuscito(posto)
        elif isinstance(esito, ServizioNonDisponibile):
            limite.restituisci(posto)
        return esito
    finally:
        limite.concludi(posto)


async def _verifica(
    email: str, password: str, *, supabase: ProviderAccesso, ammesso: Ammesso
) -> Esito:
    risposta = await supabase.accedi_con_password(email, password)
    if not isinstance(risposta, Identita):
        return risposta
    try:
        presente = await ammesso(risposta.user_id)
    except (SQLAlchemyError, OSError) as errore:  # non `Exception`: `CancelledError` passa
        log.warning("Verifica di ammissione non riuscita: %s", type(errore).__name__)
        return ServizioNonDisponibile()
    if not presente:  # account senza `User`, o bloccato: stesso esito, stesso conteggio
        return CredenzialiErrate()
    return Riuscito(user_id=risposta.user_id, email=risposta.email)
