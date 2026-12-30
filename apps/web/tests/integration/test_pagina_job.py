"""Pagina del `Job`: attesa, bozza, ogni stato ed esito (ticket 05).

Utente di test di NiceGUI, Postgres usa e getta, Storage finto, worker con `ProviderFinto`
(la risposta è il JSON sintetico). Si guarda ciò che vede l'utente.
"""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda
from spesometro_db.models import Job, Receipt
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.web.tests.integration.aiuti_bozza import vista_completa

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
PREFISSO_JOB = "/scontrini/job/"
ATTESA = 20  # tentativi da 0,1 s: caricamento e letture passano dal database
ATTESA_TIMER = 40  # il timer della pagina rilegge il `Job` ogni secondo

type Fabbrica = async_sessionmaker[AsyncSession]


def _json(nome: str) -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def _passo(fabbrica: Fabbrica, storage: StorageFinto, *risposte: dict[str, Any]) -> None:
    provider = ProviderFinto([risposta_finta(r) for r in risposte])
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )
    assert await worker.passo() is True


async def _job_con_bozza(
    fabbrica: Fabbrica, storage: StorageFinto, *risposte: dict[str, Any]
) -> uuid.UUID:
    """Un `Job` caricato ed estratto dal worker, senza passare dalla pagina di caricamento."""
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "semplice.png").read_bytes(),
        content_type="image/png",
    )
    await _passo(fabbrica, storage, *risposte)
    return job_id


async def test_dopo_il_caricamento_la_pagina_attende_e_mostra_la_bozza_da_sola(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _entra(user)
    await user.open("/scontrini/carica")
    caricamento = user.find(marker="caricamento").elements.pop()
    assert isinstance(caricamento, ui.upload)
    contenuto = (SINTETICI / "semplice.png").read_bytes()
    await caricamento.handle_uploads([ui.upload.SmallFileUpload("s.png", "image/png", contenuto)])
    await user.should_see("Estrazione in attesa", retries=ATTESA)
    assert user.back_history[-1].startswith(PREFISSO_JOB)

    await _passo(fabbrica, storage, _json("semplice.json"))

    # Nessuna riapertura: è il timer della pagina a mostrare la bozza.
    await user.should_see(marker="bozza-breve", retries=ATTESA_TIMER)
    await user.should_not_see("Estrazione in attesa")


async def test_la_bozza_mostra_catena_data_ora_totale_righe_e_sconti(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _job_con_bozza(fabbrica, storage, _json("con_sconto.json"))
    await _entra(user)

    await user.open(f"{PREFISSO_JOB}{job_id}")
    await vista_completa(user)

    await user.should_see("Catena: Lidl")
    await user.should_see("Data: 02/11/2026")
    await user.should_see("Ora: 09:12")
    await user.should_see("Totale: 10,09 €")
    assert len(user.find(marker="bozza-riga").elements) == 5
    for testo in ("BANANE", "quantità 1,250", "prezzo 2,31 €", "sconto 0,31 €"):
        await user.should_see(testo)
    await user.should_see("VUOTO A RENDERE")
    await user.should_see("prezzo -0,50 €")
    assert len(user.find(marker="bozza-sconto").elements) == 1
    await user.should_see("BUONO SCONTO ESEMPIO")
    await user.should_not_see(marker="bozza-discrepanza")


async def test_con_una_somma_che_non_torna_la_discrepanza_e_visibile_con_l_importo(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # 11,40 di righe contro 12,40 di totale; il retry dell'estrazione ripete lo stesso JSON.
    sbagliato = {**_json("semplice.json"), "totale": "12.40"}
    job_id = await _job_con_bozza(fabbrica, storage, sbagliato, sbagliato)
    await _entra(user)

    await user.open(f"{PREFISSO_JOB}{job_id}")

    await user.should_see(marker="bozza-discrepanza")
    await user.should_see("Discrepanza di -1,00 €: la somma delle righe non torna con il totale.")


async def test_data_e_ora_mancanti_si_vedono_come_mancanti(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    senza = {**_json("semplice.json"), "data": None, "ora": None}
    job_id = await _job_con_bozza(fabbrica, storage, senza)
    await _entra(user)

    await user.open(f"{PREFISSO_JOB}{job_id}")

    await user.should_see("Data: mancante")
    await user.should_see("Ora: mancante")


async def test_riaprendo_la_pagina_piu_tardi_si_ritrova_la_bozza(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _job_con_bozza(fabbrica, storage, _json("semplice.json"))
    await _entra(user)
    await user.open(f"{PREFISSO_JOB}{job_id}")
    await vista_completa(user)

    await user.open("/")
    await user.open(f"{PREFISSO_JOB}{job_id}")

    await vista_completa(user)
    await user.should_see("Totale: 11,40 €")


async def _job_preparato(
    fabbrica: Fabbrica, stato: str, risultato: dict[str, Any] | None
) -> uuid.UUID:
    job_id = await accoda(
        fabbrica, user_id=UID, tipo="estrazione_scontrino", payload={"impronta": "x"}
    )
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job).where(Job.id == job_id).values(stato=stato, risultato=risultato)
        )
    return job_id


@pytest.mark.parametrize(
    ("stato", "esito", "messaggio"),
    [
        ("running", None, "Estrazione in corso"),
        ("failed", None, "Estrazione non riuscita: riprova con un'altra foto."),
        ("done", "confermata", "Scontrino confermato e salvato."),
        ("done", "scartata", "Bozza scartata."),
        ("done", "scaduta", "Bozza scaduta: non è stata confermata entro 7 giorni."),
    ],
)
async def test_ogni_stato_ed_esito_ha_il_suo_messaggio(
    user: User, fabbrica: Fabbrica, stato: str, esito: str | None, messaggio: str
) -> None:
    risultato = None if esito is None else {"esito": esito, "estrazione_grezza": {}}
    job_id = await _job_preparato(fabbrica, stato, risultato)
    await _entra(user)

    await user.open(f"{PREFISSO_JOB}{job_id}")

    await user.should_see(messaggio)
    await user.should_not_see(marker="bozza")


async def test_il_doppione_dice_data_e_totale_dello_scontrino_gia_salvato(
    user: User, fabbrica: Fabbrica
) -> None:
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=UID,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 18, 45),
                totale=Decimal("11.40"),
            )
            .returning(Receipt.id)
        )
    risultato = {"esito": "duplicata", "receipt_id": str(receipt_id), "estrazione_grezza": {}}
    job_id = await _job_preparato(fabbrica, "done", risultato)
    await _entra(user)

    await user.open(f"{PREFISSO_JOB}{job_id}")

    await user.should_see("Questo scontrino è già salvato: 02/11/2026 18:45, totale 11,40 €.")
