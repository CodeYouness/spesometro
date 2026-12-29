"""Una scheda aperta come la vede il server: il giro del ricontrollo e gli eventi del browser."""

import asyncio

from nicegui import Client, ui
from nicegui.nicegui import _on_event
from nicegui.testing import User


async def aspetta_chiusura(user: User, client: Client) -> None:
    """Al login, col client di prima eliminato."""
    await user.should_see(marker="accedi", retries=20)
    for _ in range(50):
        if client.id not in Client.instances:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("la scheda è ancora aperta")


async def giro_di_ricontrollo(client: Client) -> None:
    """Il timer di `cornice`, senza aspettare il minuto."""
    [timer] = [
        e
        for e in client.elements.values()
        if isinstance(e, ui.timer) and "ricontrollo-sessione" in e._markers
    ]
    await timer._invoke_callback()


class Scheda:
    """La pagina `/con-gestore`: tiene l'evento da rimandare anche quando la pagina non c'è più."""

    def __init__(self, client: Client) -> None:
        self.client = client
        [bottone] = [
            e
            for e in client.elements.values()
            if isinstance(e, ui.button) and "premi" in e._markers
        ]
        self._id = bottone.id
        self._ascoltatore = next(iter(bottone._event_listeners))

    def premi(self) -> None:
        """L'evento del websocket, come lo manda un browser che non ha lasciato la pagina."""
        _on_event(
            "sid",
            {
                "client_id": self.client.id,
                "id": self._id,
                "listener_id": self._ascoltatore,
                "args": [],
            },
        )
