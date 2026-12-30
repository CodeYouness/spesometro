"""Bozze aperte nella home (ticket 08).

Utente di test di NiceGUI, Postgres usa e getta. I `Job` sono preparati direttamente nel
database con lo stato e l'esito voluti; si guarda ciò che vede l'utente nella home.
"""

import json
import uuid
from pathlib import Path
from typing import Any

from nicegui import ui
from nicegui.testing import User
from spesometro_db import accoda, crea_profilo
from spesometro_db.models import Job
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.web.tests.integration.aiuti_bozza import vista_completa

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
PREFISSO_JOB = "/scontrini/job/"

type Fabbrica = async_sessionmaker[AsyncSession]


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def _job(
    fabbrica: Fabbrica,
    stato: str,
    risultato: dict[str, Any] | None = None,
    *,
    user_id: uuid.UUID = UID,
) -> uuid.UUID:
    job_id = await accoda(
        fabbrica, user_id=user_id, tipo="estrazione_scontrino", payload={"impronta": "x"}
    )
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job).where(Job.id == job_id).values(stato=stato, risultato=risultato)
        )
    return job_id


def _bozza(esito: str) -> dict[str, Any]:
    """Un `risultato` con la bozza del JSON sintetico (Lidl, totale 11,40) e l'esito dato."""
    grezza = json.loads((SINTETICI / "semplice.json").read_text())
    return {"estrazione_grezza": grezza, "esito": esito}


def _link_delle_bozze(user: User) -> set[str]:
    link = user.find(marker="bozza-aperta").elements
    assert all(isinstance(e, ui.link) for e in link)
    return {e.props["href"] for e in link}


async def test_un_job_in_coda_compare_nella_home_con_il_link_alla_sua_pagina(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _job(fabbrica, "pending")
    await _entra(user)

    await user.should_see(marker="bozza-aperta")

    assert _link_delle_bozze(user) == {f"{PREFISSO_JOB}{job_id}"}


async def test_in_coda_in_corso_e_da_confermare_compaiono_tutte_con_la_loro_indicazione(
    user: User, fabbrica: Fabbrica
) -> None:
    in_coda = await _job(fabbrica, "pending")
    in_corso = await _job(fabbrica, "running")
    da_confermare = await _job(fabbrica, "done", _bozza("da_confermare"))
    await _entra(user)

    await user.should_see(marker="bozza-aperta")

    assert _link_delle_bozze(user) == {
        f"{PREFISSO_JOB}{in_coda}",
        f"{PREFISSO_JOB}{in_corso}",
        f"{PREFISSO_JOB}{da_confermare}",
    }
    await user.should_see("In estrazione")
    await user.should_see("Da confermare: Lidl, totale 11,40 €")


async def test_job_falliti_e_bozze_chiuse_non_compaiono(user: User, fabbrica: Fabbrica) -> None:
    aperta = await _job(fabbrica, "pending")
    await _job(fabbrica, "failed")
    for esito in ("confermata", "scartata", "duplicata", "scaduta"):
        await _job(fabbrica, "done", _bozza(esito))
    await _entra(user)

    await user.should_see(marker="bozza-aperta")

    assert _link_delle_bozze(user) == {f"{PREFISSO_JOB}{aperta}"}


async def test_le_bozze_dell_altro_utente_non_compaiono(user: User, fabbrica: Fabbrica) -> None:
    altro = uuid.UUID("99999999-8888-7777-6666-555555555555")
    await crea_profilo(fabbrica, altro)
    mia = await _job(fabbrica, "pending")
    await _job(fabbrica, "pending", user_id=altro)
    await _job(fabbrica, "done", _bozza("da_confermare"), user_id=altro)
    await _entra(user)

    await user.should_see(marker="bozza-aperta")

    assert _link_delle_bozze(user) == {f"{PREFISSO_JOB}{mia}"}


async def test_senza_bozze_aperte_la_home_non_mostra_l_elenco(
    user: User, fabbrica: Fabbrica
) -> None:
    await _job(fabbrica, "failed")
    await _job(fabbrica, "done", _bozza("confermata"))
    await _entra(user)

    await user.should_see(marker="link-caricamento")
    await user.should_see(marker="esci")
    await user.should_not_see(marker="bozze-aperte")
    await user.should_not_see(marker="bozza-aperta")


async def test_dal_link_si_arriva_alla_pagina_del_job(user: User, fabbrica: Fabbrica) -> None:
    await _job(fabbrica, "done", _bozza("da_confermare"))
    await _entra(user)

    user.find(marker="bozza-aperta").click()

    await user.should_see(marker="bozza-breve", retries=20)
    await vista_completa(user)
    await user.should_see("Totale: 11,40 €")
