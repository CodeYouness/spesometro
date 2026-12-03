"""Scarto, scadenza, pulizie dei file e kill switch dei volantini (ticket 12)."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_web.storage import ErroreStorage, StorageFinto
from spesometro_web.volantini.pulizie import esegui_pulizie_volantini, preparazione_scaduta
from sqlalchemy import text

from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    ATTESA,
    Fabbrica,
    compila_testata,
    entra,
    esegui_tutto,
    immagini,
    invia,
    offerta,
    preparazione_della_pagina,
    righe,
    risposta_pagina,
    scrivi,
    volantino_in_estrazione,
    worker,
)


def test_preparazione_scaduta_dopo_sette_giorni() -> None:
    adesso = datetime(2026, 12, 3, 12, tzinfo=ADESSO.tzinfo)
    otto = adesso - timedelta(days=8)
    sei = adesso - timedelta(days=6)
    assert preparazione_scaduta(creato_il=otto, esito="da_confermare", adesso=adesso)
    assert not preparazione_scaduta(creato_il=sei, esito="da_confermare", adesso=adesso)
    assert not preparazione_scaduta(creato_il=otto, esito="confermata", adesso=adesso)


async def _preparazione_da_confermare(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> uuid.UUID:
    await invia(user, immagini(2))
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    job_id = preparazione_della_pagina(user)
    w, _ = worker(fabbrica, storage)
    assert await w.passo()
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    return job_id


async def test_scartare_la_preparazione_chiude_e_svuota_il_bucket(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await entra(user)
    job_id = await _preparazione_da_confermare(user, fabbrica, storage_volantini)
    assert len(storage_volantini.oggetti) == 2

    user.find(marker="scarta-preparazione").click()
    await user.should_see("Preparazione scartata.", retries=ATTESA)

    [job] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "scartata"
    assert storage_volantini.oggetti == {}
    assert await righe(fabbrica, "SELECT id FROM flyer") == []


async def _invecchia(fabbrica: Fabbrica, job_id: object, giorni: int) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET creato_il = :quando WHERE id = :id"),
            {"quando": ADESSO - timedelta(days=giorni), "id": job_id},
        )


async def test_preparazione_di_otto_giorni_scade_e_perde_i_file_una_di_sei_resta(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await entra(user)
    vecchia = await _preparazione_da_confermare(user, fabbrica, storage_volantini)
    await user.open("/volantini/carica")
    await invia(user, immagini(3))
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    recente = preparazione_della_pagina(user)
    w, _ = worker(fabbrica, storage_volantini)
    assert await w.passo()
    await _invecchia(fabbrica, vecchia, 8)
    await _invecchia(fabbrica, recente, 6)

    for _ in range(2):  # ripetibile: un file già assente non è un errore
        await esegui_pulizie_volantini(
            session_factory=fabbrica, storage=storage_volantini, adesso=ADESSO
        )

    esiti = {
        r["id"]: r["risultato"]["esito"]
        for r in await righe(fabbrica, "SELECT id, risultato FROM job")
    }
    assert (esiti[vecchia], esiti[recente]) == ("scaduta", "da_confermare")
    assert all(str(recente) in p for p in storage_volantini.oggetti)
    assert len(storage_volantini.oggetti) == 3


async def test_pulizie_dei_file_delle_pagine_di_volantini_eliminati_e_non_inclusi(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    # Un volantino con una pagina fallita (file tenuto), poi eliminato direttamente nel
    # database: il file resta orfano finché la pulizia non lo toglie.
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=2)
    w, _ = worker(
        fabbrica, storage_volantini, [RuntimeError("x"), risposta_pagina(offerta("Latte"))]
    )
    await esegui_tutto(w)
    async with fabbrica() as session, session.begin():
        await session.execute(
            text(
                "UPDATE job SET stato = 'failed' WHERE tipo = 'estrazione_pagina_volantino' "
                "AND stato <> 'done'"
            )
        )
    assert len(storage_volantini.oggetti) == 1
    await esegui_pulizie_volantini(
        session_factory=fabbrica, storage=storage_volantini, adesso=ADESSO
    )
    assert len(storage_volantini.oggetti) == 1  # il volantino esiste: si può riprovare

    async with fabbrica() as session, session.begin():
        await session.execute(text("DELETE FROM flyer WHERE id = :id"), {"id": flyer_id})
    await esegui_pulizie_volantini(
        session_factory=fabbrica, storage=storage_volantini, adesso=ADESSO
    )
    assert storage_volantini.oggetti == {}

    # Testata confermata «non incluso» con lo Storage giù al momento: le pulizie tolgono le pagine.
    await entra(user)
    await _preparazione_da_confermare(user, fabbrica, storage_volantini)
    compila_testata(user)
    scrivi(user, "campo-incluso", False)
    storage_volantini.elimina = _guasto  # type: ignore[method-assign]
    user.find(marker="conferma-testata").click()
    await user.should_see(marker="volantino-stato", retries=ATTESA)
    assert len(storage_volantini.oggetti) == 2
    del storage_volantini.elimina
    await esegui_pulizie_volantini(
        session_factory=fabbrica, storage=storage_volantini, adesso=ADESSO
    )
    assert storage_volantini.oggetti == {}


async def _pulisci(fabbrica: Fabbrica, storage: StorageFinto) -> None:
    await esegui_pulizie_volantini(session_factory=fabbrica, storage=storage, adesso=ADESSO)


async def _guasto(percorso: str) -> None:
    raise ErroreStorage("Storage giù")


@pytest.fixture
def _caricamento_spento() -> Iterator[None]:
    nicegui_app.state.caricamento_volantini_acceso_di_test = False
    yield
    del nicegui_app.state.caricamento_volantini_acceso_di_test


@pytest.fixture
def user_spento(_caricamento_spento: None, user: User) -> User:
    return user


async def test_con_il_caricamento_spento_la_pagina_lo_dice_e_nulla_si_accoda(
    user_spento: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    user = user_spento
    await entra(user)
    await invia(user, immagini(1))
    await user.should_see(marker="caricamento-spento", retries=ATTESA)
    uploader = user.find(marker="caricamento-volantino").elements.pop()
    assert not uploader.enabled
    assert await righe(fabbrica, "SELECT id FROM job") == []
    assert storage_volantini.oggetti == {}
