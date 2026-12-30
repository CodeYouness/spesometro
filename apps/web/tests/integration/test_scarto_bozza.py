"""Scarto della bozza (ticket 14).

Postgres usa e getta, Storage finto, `ProviderFinto` con il JSON sintetico: caricamento →
passo del worker → scarto. Si guarda ciò che c'è nel database e nello Storage, e ciò che vede
l'utente nella pagina del `Job`.
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nicegui import ui
from nicegui.testing import User
from spesometro_core import Scontrino
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino, cerca_doppione
from spesometro_web.salvataggio.conferma import Confermata, conferma_bozza, scarta_bozza
from spesometro_web.salvataggio.vista_bozza import AVVISO_SCARTO
from spesometro_web.storage import ErroreStorage, StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.web.tests.integration.aiuti_bozza import vista_completa

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ALTRO = uuid.UUID("66666666-7777-8888-9999-000000000000")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
ATTESA = 20  # tentativi da 0,1 s: lo scarto scrive sul database
SCONTRINO = json.loads((SINTETICI / "con_sconto.json").read_text())

type Fabbrica = async_sessionmaker[AsyncSession]


async def _bozza(fabbrica: Fabbrica, storage: StorageFinto) -> uuid.UUID:
    """Un `Job` caricato ed estratto dal worker: una bozza `da_confermare` di `UID`."""
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "con_sconto.png").read_bytes(),
        content_type="image/png",
    )
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([risposta_finta(SCONTRINO)]),
        orologio=lambda: ADESSO,
    )
    assert await worker.passo() is True
    return job_id


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _job(fabbrica: Fabbrica, job_id: uuid.UUID) -> RowMapping:
    (job,) = await _righe(fabbrica, "SELECT stato, risultato FROM job WHERE id = :id", id=job_id)
    return job


async def test_scartando_la_bozza_l_esito_e_scartata_e_l_originale_sparisce(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage)
    assert f"{UID}/{job_id}" in storage.oggetti

    assert await scarta_bozza(fabbrica, storage, user_id=UID, job_id=job_id) is True

    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "scartata")
    assert job["risultato"]["estrazione_grezza"] == SCONTRINO
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    assert f"{UID}/{job_id}" not in storage.oggetti


async def test_dopo_lo_scarto_lo_stesso_file_non_e_un_doppione(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage)
    contenuto = (SINTETICI / "con_sconto.png").read_bytes()
    assert await cerca_doppione(fabbrica, user_id=UID, contenuto=contenuto) is not None

    await scarta_bozza(fabbrica, storage, user_id=UID, job_id=job_id)

    assert await cerca_doppione(fabbrica, user_id=UID, contenuto=contenuto) is None


class _StorageCheNonElimina(StorageFinto):
    async def elimina(self, percorso: str) -> None:
        raise ErroreStorage("Storage: elimina non riuscita (HTTP 503)")


async def test_se_l_eliminazione_fallisce_l_esito_resta_scartata(fabbrica: Fabbrica) -> None:
    storage = _StorageCheNonElimina()
    job_id = await _bozza(fabbrica, storage)

    assert await scarta_bozza(fabbrica, storage, user_id=UID, job_id=job_id) is True

    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "scartata")
    assert f"{UID}/{job_id}" in storage.oggetti  # lo toglie la pulizia


async def test_una_bozza_gia_confermata_non_si_scarta(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage)
    confermata = await conferma_bozza(
        fabbrica,
        storage,
        user_id=UID,
        job_id=job_id,
        scontrino=Scontrino.model_validate(SCONTRINO),
        adesso=ADESSO,
    )
    assert isinstance(confermata, Confermata)
    prima = await _job(fabbrica, job_id)

    assert await scarta_bozza(fabbrica, storage, user_id=UID, job_id=job_id) is False

    assert await _job(fabbrica, job_id) == prima
    (receipt,) = await _righe(fabbrica, "SELECT id FROM receipt")
    assert receipt["id"] == confermata.receipt_id


async def test_il_job_dell_altro_utente_non_si_scarta(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage)
    await crea_profilo(fabbrica, ALTRO)
    prima = await _job(fabbrica, job_id)

    assert await scarta_bozza(fabbrica, storage, user_id=ALTRO, job_id=job_id) is False

    assert await _job(fabbrica, job_id) == prima
    assert prima["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti


# Pagina del `Job`: utente di test di NiceGUI, login finto di `nicegui_main.py`.


async def _apri_bozza(user: User, job_id: uuid.UUID) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)
    await user.open(f"/scontrini/job/{job_id}")
    await vista_completa(user)


def _dialogo(user: User) -> ui.dialog:
    (dialogo,) = user.find(marker="dialogo-scarto").elements
    assert isinstance(dialogo, ui.dialog)
    return dialogo


async def test_scartando_dalla_pagina_si_vede_la_bozza_scartata(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage)
    await _apri_bozza(user, job_id)

    user.find(marker="scarta").click()
    assert _dialogo(user).value is True
    await user.should_see(AVVISO_SCARTO)
    user.find(marker="scarta-conferma").click()

    await user.should_see("Bozza scartata.", retries=ATTESA)
    await user.should_not_see(marker="bozza")
    assert (await _job(fabbrica, job_id))["risultato"]["esito"] == "scartata"
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    assert f"{UID}/{job_id}" not in storage.oggetti


async def test_annullando_lo_scarto_la_bozza_resta(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage)
    await _apri_bozza(user, job_id)

    user.find(marker="scarta").click()
    user.find(marker="scarta-annulla").click()

    # Chiuso, il dialog resta un elemento della pagina (NiceGUI): si guarda il suo valore.
    assert _dialogo(user).value is False
    await vista_completa(user)
    assert (await _job(fabbrica, job_id))["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti
