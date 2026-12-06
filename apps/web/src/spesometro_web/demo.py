"""Fascia dell'account demo: «storico sintetico» su ogni pagina autenticata (SPEC §8, ADR 0028).

L'account demo arriva da `DEMO_USER_ID` (`Impostazioni.demo_user_id`) e `mount_ui` lo imposta
una volta all'avvio. Ogni pagina autenticata chiama `fascia_demo` in cima: la fascia compare
solo se l'utente della sessione è la demo, mai sul login.
"""

import uuid

from nicegui import ui

from spesometro_web.sessione import utente_corrente_id

TESTO_FASCIA = "Account demo: storico sintetico generato da script"

_demo_user_id: uuid.UUID | None = None


def imposta_account_demo(user_id: uuid.UUID | None) -> None:
    """Lo chiama `mount_ui`; `None` = nessun account demo (nessuna fascia)."""
    global _demo_user_id
    _demo_user_id = user_id


def e_account_demo(user_id: uuid.UUID | None) -> bool:
    return user_id is not None and user_id == _demo_user_id


def fascia_demo() -> None:
    """La fascia in cima alla pagina, solo per l'account demo."""
    if e_account_demo(utente_corrente_id()):
        ui.label(TESTO_FASCIA).classes("w-full bg-amber-100 text-amber-900 px-3 py-1 rounded").mark(
            "fascia-demo"
        )
