"""Conferma della bozza: nasce il `Receipt` (ticket 06).

Postgres usa e getta, Storage finto, `ProviderFinto` con la risposta del JSON sintetico:
caricamento → passo del worker → conferma. Si guarda ciò che c'è nel database e nello Storage.
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from nicegui.testing import User
from spesometro_core.estrazione_scontrino import VERSIONE_PROMPT
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino, impronta
from spesometro_web.salvataggio.conferma import (
    Bloccata,
    Confermata,
    NonConfermabile,
    conferma_bozza,
)
from spesometro_web.salvataggio.letture import job_di_estrazione
from spesometro_web.salvataggio.vista_bozza import scontrino_della_bozza
from spesometro_web.storage import ErroreStorage, StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ALTRO = uuid.UUID("66666666-7777-8888-9999-000000000000")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
PREFISSO_JOB = "/scontrini/job/"
ATTESA = 20  # tentativi da 0,1 s: la conferma scrive sul database

type Fabbrica = async_sessionmaker[AsyncSession]


def _json(nome: str) -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


async def _bozza(fabbrica: Fabbrica, storage: StorageFinto, *risposte: dict[str, Any]) -> uuid.UUID:
    """Un `Job` caricato ed estratto dal worker: una bozza `da_confermare` di `UID`."""
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "con_sconto.png").read_bytes(),
        content_type="image/png",
    )
    provider = ProviderFinto([risposta_finta(r) for r in risposte])
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )
    assert await worker.passo() is True
    return job_id


async def _conferma(
    fabbrica: Fabbrica, storage: StorageFinto, job_id: uuid.UUID, *, user_id: uuid.UUID = UID
) -> object:
    """Conferma la bozza così com'è estratta, come fa la pagina."""
    job = await job_di_estrazione(fabbrica, user_id=UID, job_id=job_id)
    assert job is not None
    scontrino = scontrino_della_bozza(job.risultato or {})
    return await conferma_bozza(
        fabbrica, storage, user_id=user_id, job_id=job_id, scontrino=scontrino
    )


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def test_la_conferma_salva_receipt_e_righe_a_nome_dell_utente(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    (receipt,) = await _righe(fabbrica, "SELECT * FROM receipt")
    assert receipt["id"] == esito.receipt_id
    assert receipt["user_id"] == UID
    assert receipt["catena"] == "lidl"
    assert receipt["data_ora"] == datetime(2026, 11, 2, 9, 12)
    assert receipt["totale"] == Decimal("10.09")
    assert receipt["impronta"] == impronta((SINTETICI / "con_sconto.png").read_bytes())
    assert receipt["sconti_scontrino"] == [
        {"descrizione": "BUONO SCONTO ESEMPIO", "importo": "0.50"}
    ]
    grezza = receipt["estrazione_grezza"]
    assert grezza["json"] == _json("con_sconto.json")
    assert grezza["modello"] == "claude-haiku-5-5"
    assert grezza["versione_prompt"] == VERSIONE_PROMPT
    assert grezza["tentativi"] == 1

    righe = await _righe(
        fabbrica, "SELECT * FROM receipt_line WHERE receipt_id = :id", id=esito.receipt_id
    )
    assert len(righe) == 5
    assert {r["user_id"] for r in righe} == {UID}


async def test_le_righe_hanno_provenienza_scontrino_auto_e_nessun_prodotto(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    righe = await _righe(fabbrica, "SELECT * FROM receipt_line ORDER BY testo_grezzo")
    assert len(righe) == 5
    for riga in righe:
        assert riga["fonte"] == "scontrino"
        assert riga["fonte_id"] == esito.receipt_id
        assert riga["stato"] == "auto"
        assert riga["product_id"] is None
    banane = next(r for r in righe if r["testo_grezzo"] == "BANANE")
    assert (banane["quantita"], banane["prezzo"], banane["sconto"]) == (
        Decimal("1.250"),
        Decimal("2.31"),
        Decimal("0.31"),
    )


async def test_una_riga_a_prezzo_negativo_si_salva_con_il_suo_prezzo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    await _conferma(fabbrica, storage, job_id)

    (vuoto,) = await _righe(
        fabbrica, "SELECT prezzo FROM receipt_line WHERE testo_grezzo = 'VUOTO A RENDERE'"
    )
    assert vuoto["prezzo"] == Decimal("-0.50")


async def test_il_job_e_confermato_con_l_id_del_receipt_e_l_originale_sparisce(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    assert f"{UID}/{job_id}" in storage.oggetti

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    (job,) = await _righe(fabbrica, "SELECT stato, risultato FROM job WHERE id = :id", id=job_id)
    assert job["stato"] == "done"
    assert job["risultato"]["esito"] == "confermata"
    assert job["risultato"]["receipt_id"] == str(esito.receipt_id)
    # Il costo resta nel `Job`.
    assert Decimal(job["risultato"]["costo_usd"]) > 0
    assert f"{UID}/{job_id}" not in storage.oggetti


class StorageCheNonElimina(StorageFinto):
    async def elimina(self, percorso: str) -> None:
        raise ErroreStorage("Storage: elimina non riuscita (HTTP 503)")


async def test_se_l_eliminazione_fallisce_lo_scontrino_resta_salvato_e_confermato(
    fabbrica: Fabbrica,
) -> None:
    storage = StorageCheNonElimina()
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "confermata"
    # L'originale resta: lo eliminerà la pulizia.
    assert f"{UID}/{job_id}" in storage.oggetti


async def test_una_seconda_conferma_non_crea_un_secondo_receipt(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    prima = await _conferma(fabbrica, storage, job_id)

    seconda = await _conferma(fabbrica, storage, job_id)

    assert seconda == prima
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    assert len(await _righe(fabbrica, "SELECT id FROM receipt_line")) == 5


async def test_due_conferme_concorrenti_creano_un_solo_receipt(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    prima, seconda = await asyncio.gather(
        _conferma(fabbrica, storage, job_id), _conferma(fabbrica, storage, job_id)
    )

    assert prima == seconda
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1


async def test_senza_data_la_conferma_e_bloccata_e_nulla_cambia(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, {**_json("con_sconto.json"), "data": None})

    esito = await _conferma(fabbrica, storage, job_id)

    assert esito == Bloccata("Per confermare servono data e ora: manca la data.")
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti


async def test_la_conferma_di_un_job_di_un_altro_utente_non_scrive_nulla(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await crea_profilo(fabbrica, ALTRO)

    esito = await _conferma(fabbrica, storage, job_id, user_id=ALTRO)

    assert esito == NonConfermabile()
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti


# Pagina del `Job`: utente di test di NiceGUI, login finto di `nicegui_main.py`.


async def _apri_bozza(user: User, job_id: uuid.UUID) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")
    await user.open(f"{PREFISSO_JOB}{job_id}")
    await user.should_see(marker="bozza")


async def test_dopo_la_conferma_la_pagina_mostra_lo_scontrino_confermato(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _apri_bozza(user, job_id)

    user.find(marker="conferma").click()

    await user.should_see("Scontrino confermato e salvato.", retries=ATTESA)
    await user.should_not_see(marker="bozza")
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1


async def test_senza_ora_la_pagina_dice_che_la_conferma_e_bloccata(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, {**_json("con_sconto.json"), "ora": None})
    await _apri_bozza(user, job_id)

    user.find(marker="conferma").click()

    await user.should_see("Per confermare servono data e ora: manca l'ora.", retries=ATTESA)
    await user.should_see(marker="bozza")
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []


async def test_con_una_discrepanza_la_pagina_avvisa_e_la_conferma_riesce(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # Il retry dell'estrazione ripete lo stesso JSON: la discrepanza resta.
    sbagliato = {**_json("con_sconto.json"), "totale": "11.09"}
    job_id = await _bozza(fabbrica, storage, sbagliato, sbagliato)
    await _apri_bozza(user, job_id)

    await user.should_see(marker="avviso-conferma")
    await user.should_see(
        "La somma non torna: confermando, lo scontrino si salva con la discrepanza."
    )
    user.find(marker="conferma").click()

    await user.should_see("Scontrino confermato e salvato.", retries=ATTESA)
    (receipt,) = await _righe(fabbrica, "SELECT totale FROM receipt")
    assert receipt["totale"] == Decimal("11.09")
