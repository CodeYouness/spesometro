"""Lo stato del conto (S5-16): un conto con `bloccato_il` non entra, non accoda lavori e non si
serve. L'unica definizione: la usano login, sessioni, coda, guardrail e connettore."""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, exists

from spesometro_db.models import User


class ContoNonAttivo(Exception):
    """Il conto è bloccato o non esiste più: il lavoro non si accoda."""


def conto_attivo(user_id: uuid.UUID | Any) -> ColumnElement[bool]:
    """Il conto `user_id` (un valore, o la colonna di un'altra tabella) esiste e non è bloccato."""
    return exists().where(User.id == user_id, User.bloccato_il.is_(None))
