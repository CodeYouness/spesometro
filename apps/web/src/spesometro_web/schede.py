"""Chiusura sul server delle schede aperte di una sessione (S5-16).

Mandare il browser al login non basta: la pagina resta viva finché il server non ne elimina il
client. Da quel momento NiceGUI scarta ogni suo evento.
"""

import asyncio
from collections.abc import Sequence

from nicegui import Client, background_tasks

LOGIN = "/login"
PASSO_INVIO_S = 0.02
PASSI_DI_INVIO = 50  # un secondo al più


def _della_sessione(client: Client, id_sessione: str) -> bool:
    try:
        return client.request.session.get("id") == id_sessione
    except (RuntimeError, AssertionError):  # client senza richiesta, o richiesta senza sessione
        return False


def chiudi_schede(id_sessione: str) -> None:
    """Porta al login ed elimina tutte le schede aperte ora con quella sessione.

    In un task a parte: eliminare un client annulla i suoi timer, e a chiamare può essere uno di
    quelli.
    """
    schede = [c for c in list(Client.instances.values()) if _della_sessione(c, id_sessione)]
    if schede:
        background_tasks.create(_chiudi(schede), name="chiudi-schede")


async def _chiudi(schede: Sequence[Client]) -> None:
    collegate = [c for c in schede if c.has_socket_connection]
    for client in collegate:
        client.open(LOGIN)
    try:
        # Eliminato il client, i messaggi non ancora spediti si perdono.
        for _ in range(PASSI_DI_INVIO):
            if not any(c.outbox.messages for c in collegate):
                break
            await asyncio.sleep(PASSO_INVIO_S)
    finally:
        for client in schede:
            if client.id in Client.instances:
                # Il browser che ha già lasciato la pagina ha un'eliminazione in attesa: farebbe
                # la stessa cosa una seconda volta, con un errore nel log.
                for attesa in client._delete_tasks.values():
                    attesa.cancel()
                client.delete()
