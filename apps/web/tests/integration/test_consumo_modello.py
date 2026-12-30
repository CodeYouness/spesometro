"""Riga «modello · tempo · costo» sotto scontrino e volantino (rifiniture 05): dati sintetici
scritti nel database, si guarda ciò che vede l'utente."""

import uuid
from datetime import UTC, datetime
from typing import Any

from nicegui.testing import User
from spesometro_db.models import Job
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .aiuti_volantini import crea_flyer

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ATTESA = 20

type Fabbrica = async_sessionmaker[AsyncSession]


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def _job(fabbrica: Fabbrica, **valori: Any) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(Job)
            .values(user_id=UID, stato="done", creato_il=datetime.now(UTC), **valori)
            .returning(Job.id)
        )


async def test_lo_scontrino_mostra_modello_tempo_e_costo(user: User, fabbrica: Fabbrica) -> None:
    job_id = await _job(
        fabbrica,
        tipo="estrazione_scontrino",
        payload={},
        risultato={
            "esito": "scartata",
            "modello": "claude-haiku-5-5",
            "durata_s": 4.2,
            "costo_usd": "0.0031",
        },
    )
    await _entra(user)

    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see("claude-haiku-5-5 · 4,2 s · 0,003 USD", retries=ATTESA)


async def test_senza_modello_nessuna_riga(user: User, fabbrica: Fabbrica) -> None:
    job_id = await _job(
        fabbrica, tipo="estrazione_scontrino", payload={}, risultato={"esito": "scartata"}
    )
    await _entra(user)

    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see("Bozza scartata.", retries=ATTESA)
    await user.should_not_see(marker="consumo-job")


async def test_il_volantino_somma_le_pagine(user: User, fabbrica: Fabbrica) -> None:
    flyer_id = await crea_flyer(fabbrica, UID, numero_pagine=2)
    for pagina, risultato in (
        (1, {"modello": "claude-haiku-5-5", "durata_s": 3.1, "costo_usd": "0.004"}),
        # Pagina di prima del 9/12: `tempo_s`, niente `durata_s`.
        (2, {"modello": "claude-haiku-5-5", "tempo_s": 2.0, "costo_usd": "0.005"}),
    ):
        await _job(
            fabbrica,
            tipo="estrazione_pagina_volantino",
            payload={"flyer_id": str(flyer_id), "pagina": pagina, "percorso": "x"},
            risultato=risultato,
        )
    await _entra(user)

    await user.open(f"/volantini/{flyer_id}")

    await user.should_see("claude-haiku-5-5 · 5,1 s · 0,009 USD", retries=ATTESA)
