"""Login, deploy e uscita con l'archivio vero, e la pulizia oraria delle sessioni (ADR 0042)."""

import uuid
from datetime import timedelta

from nicegui import app
from nicegui.testing import User
from spesometro_db.models import SessioneAccesso
from spesometro_web.salvataggio import _pulizie
from spesometro_web.sessione import DURATA_SESSIONE
from spesometro_web.storage import StorageFinto
from sqlalchemy import select

from .conftest import UID, Fabbrica


async def _righe(fabbrica: Fabbrica) -> list[uuid.UUID]:
    async with fabbrica() as session:
        return list(await session.scalars(select(SessioneAccesso.user_id)))


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def test_login_deploy_e_uscita(user: User, fabbrica: Fabbrica) -> None:
    await _entra(user)
    assert await _righe(fabbrica) == [UID]
    with user:
        app.storage.user.clear()  # il container nuovo

    await user.open("/altra")
    await user.should_see(marker="pagina-altra")
    await user.open("/")
    user.find(marker="esci").click()

    await user.should_see(marker="accedi", retries=20)
    assert await _righe(fabbrica) == []


async def test_la_passata_oraria_toglie_solo_le_sessioni_scadute(
    user: User, fabbrica: Fabbrica
) -> None:
    await _entra(user)
    async with fabbrica() as session:
        login = await session.scalar(select(SessioneAccesso.login_at))
    assert login is not None

    for adesso, attese in (
        (login + DURATA_SESSIONE - timedelta(minutes=1), [UID]),
        (login + DURATA_SESSIONE, []),
    ):
        await _pulizie(
            session_factory=fabbrica,
            storage=StorageFinto(),
            storage_volantini=None,
            adesso=adesso,
        )
        assert await _righe(fabbrica) == attese
