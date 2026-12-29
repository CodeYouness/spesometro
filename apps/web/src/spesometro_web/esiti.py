"""Esiti dell'accesso."""

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class Riuscito:
    """Solo identificativo ed email: mai token."""

    user_id: uuid.UUID
    email: str


@dataclass(frozen=True)
class CredenzialiErrate:
    """Credenziali errate, account senza `User` o bloccato: stesso esito, stesso messaggio."""


@dataclass(frozen=True)
class ServizioNonDisponibile:
    """Timeout, rete, 5xx, 429 o risposta anomala di Supabase Auth."""


@dataclass(frozen=True)
class TroppiTentativi:
    """Limite per indirizzo raggiunto: Supabase non viene chiamato."""


@dataclass(frozen=True)
class TentativoInCorso:
    """Per questa email c'è già un tentativo in corso, o troppi aspettano: questo non si prova."""


type EsitoNegativo = CredenzialiErrate | ServizioNonDisponibile | TroppiTentativi | TentativoInCorso
type Esito = Riuscito | EsitoNegativo
