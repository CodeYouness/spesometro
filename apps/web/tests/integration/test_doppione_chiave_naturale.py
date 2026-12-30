"""Doppione per chiave naturale a fine estrazione (ticket 10).

Postgres usa e getta, Storage finto, `ProviderFinto` con il JSON sintetico. Il `Receipt` già
salvato si inserisce direttamente nel database: la conferma che lo crea è di un altro ticket.
Si guarda il `Job` nel database, l'originale nello Storage finto e ciò che vede l'utente.
"""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo
from spesometro_db.models import Receipt
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.storage import ErroreStorage, StorageFinto
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ALTRO = uuid.UUID("99999999-8888-7777-6666-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
SCONTRINO = json.loads((SINTETICI / "semplice.json").read_text())  # lidl, 02/11 18:45, 11,40

type Fabbrica = async_sessionmaker[AsyncSession]


async def _receipt(
    fabbrica: Fabbrica, user_id: uuid.UUID, data_ora: datetime = datetime(2026, 11, 2, 18, 45)
) -> uuid.UUID:
    await crea_profilo(fabbrica, user_id)
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(user_id=user_id, catena="lidl", data_ora=data_ora, totale=Decimal("11.40"))
            .returning(Receipt.id)
        )
    assert receipt_id is not None
    return receipt_id


async def _caricato_ed_estratto(
    fabbrica: Fabbrica, storage: StorageFinto, risposta: dict[str, Any]
) -> tuple[uuid.UUID, str]:
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "semplice.png").read_bytes(),
        content_type="image/png",
    )
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([risposta_finta(risposta)]),
        orologio=lambda: ADESSO,
    )
    assert await worker.passo() is True
    return job_id, f"{UID}/{job_id}"


async def _job(fabbrica: Fabbrica, job_id: uuid.UUID) -> RowMapping:
    async with fabbrica() as session:
        risultato = await session.execute(
            text("SELECT stato, risultato FROM job WHERE id = :id"), {"id": job_id}
        )
        return risultato.mappings().one()


async def test_uno_scontrino_gia_salvato_rende_il_job_un_doppione_e_elimina_l_originale(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    receipt_id = await _receipt(fabbrica, UID)

    job_id, percorso = await _caricato_ed_estratto(fabbrica, storage, SCONTRINO)

    job = await _job(fabbrica, job_id)
    assert job["stato"] == "done"
    assert job["risultato"]["esito"] == "duplicata"
    assert job["risultato"]["receipt_id"] == str(receipt_id)
    assert job["risultato"]["estrazione_grezza"]["totale"] == "11.40"
    assert Decimal(job["risultato"]["costo_usd"]) > 0
    assert percorso not in storage.oggetti


async def test_lo_scontrino_dell_altro_utente_non_rende_doppione(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _receipt(fabbrica, ALTRO)

    job_id, percorso = await _caricato_ed_estratto(fabbrica, storage, SCONTRINO)

    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "da_confermare")
    assert "receipt_id" not in job["risultato"]
    assert percorso in storage.oggetti


async def test_senza_ora_il_controllo_si_rimanda_alla_conferma(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # Stessa catena, data e totale; l'ora nel database è quella che il modello non ha letto.
    await _receipt(fabbrica, UID)

    job_id, percorso = await _caricato_ed_estratto(fabbrica, storage, {**SCONTRINO, "ora": None})

    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "da_confermare")
    assert percorso in storage.oggetti


async def test_un_altro_orario_non_e_un_doppione(fabbrica: Fabbrica, storage: StorageFinto) -> None:
    await _receipt(fabbrica, UID, data_ora=datetime(2026, 11, 2, 18, 46))

    job_id, _ = await _caricato_ed_estratto(fabbrica, storage, SCONTRINO)

    assert (await _job(fabbrica, job_id))["risultato"]["esito"] == "da_confermare"


class _StorageCheNonElimina(StorageFinto):
    async def elimina(self, percorso: str) -> None:
        raise ErroreStorage("Storage: elimina non riuscita (HTTP 503)")


async def test_se_l_eliminazione_fallisce_l_esito_resta_duplicata(fabbrica: Fabbrica) -> None:
    storage = _StorageCheNonElimina()
    receipt_id = await _receipt(fabbrica, UID)

    job_id, percorso = await _caricato_ed_estratto(fabbrica, storage, SCONTRINO)

    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "duplicata")
    assert job["risultato"]["receipt_id"] == str(receipt_id)
    assert percorso in storage.oggetti  # lo toglie la pulizia


async def test_la_pagina_del_job_dice_data_e_totale_dello_scontrino_gia_salvato(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _receipt(fabbrica, UID)
    job_id, _ = await _caricato_ed_estratto(fabbrica, storage, SCONTRINO)
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)

    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see("Questo scontrino è già salvato: 02/11/2026 18:45, totale 11,40 €.")
    await user.should_not_see(marker="bozza")
