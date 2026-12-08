"""Fascia dell'account demo: «storico sintetico» su ogni pagina autenticata (SPEC §8, ADR 0028).

L'account demo arriva da `DEMO_USER_ID` (`Impostazioni.demo_user_id`) e `mount_ui` lo imposta
una volta all'avvio. Ogni pagina autenticata chiama `fascia_demo` in cima, tramite `cornice`:
la fascia compare solo se l'utente della sessione è la demo, mai sul login.
"""

import uuid

from nicegui import ui

TESTO_FASCIA = "Storico sintetico · account demo generato da script"

_demo_user_id: uuid.UUID | None = None


def imposta_account_demo(user_id: uuid.UUID | None) -> None:
    """Lo chiama `mount_ui`; `None` = nessun account demo (nessuna fascia)."""
    global _demo_user_id
    _demo_user_id = user_id


def e_account_demo(user_id: uuid.UUID | None) -> bool:
    return user_id is not None and user_id == _demo_user_id


def fascia_demo(user_id: uuid.UUID) -> None:
    """La fascia in cima alla pagina, solo per l'account demo (`user_id` dalla sessione)."""
    if e_account_demo(user_id):
        # La striscia «copia non fiscale» dello scontrino (DESIGN.md, «Fascia demo»).
        ui.label(TESTO_FASCIA).classes("sc-fascia-demo sc-etichetta").mark("fascia-demo")
