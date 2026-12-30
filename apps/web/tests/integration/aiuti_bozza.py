"""La vista completa di una bozza nei test: quella che torna si apre nella vista breve (S6-2)."""

import contextlib

from nicegui.testing import User


async def vista_completa(user: User) -> None:
    with contextlib.suppress(AssertionError):  # già completa: manca la data, o non torna
        user.find(marker="apri-correzione").click()
    await user.should_see(marker="bozza")
