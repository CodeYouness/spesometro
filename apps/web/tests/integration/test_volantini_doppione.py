"""Doppione del volantino per impronta (ticket 05)."""

import uuid

from nicegui.testing import User
from spesometro_db import crea_profilo
from spesometro_db.volantini import TIPO_PREPARAZIONE
from spesometro_web.storage import StorageFinto
from spesometro_web.volantini.caricamento import (
    GiaSalvato,
    PreparazioneGiaAperta,
    cerca_doppione,
)

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    Fabbrica,
    compila_testata,
    crea_flyer,
    entra,
    esegui_tutto,
    invia,
    pdf_sintetico,
    preparazione_della_pagina,
    righe,
    worker,
)

PDF = pdf_sintetico(2)
FILE = [("volantino.pdf", "application/pdf", PDF)]


async def test_lo_stesso_pdf_dopo_la_conferma_e_respinto_con_catena_e_validita(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await entra(user)
    await invia(user, FILE)
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    w, _ = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    compila_testata(user, "eurospin")
    user.find(marker="conferma-testata").click()
    await user.should_see(marker="volantino-avanzamento", retries=ATTESA)
    oggetti_prima = dict(storage_volantini.oggetti)
    job_prima = await righe(fabbrica, "SELECT id FROM job")

    await invia(user, FILE)

    await user.should_see(
        "Volantino già caricato: Eurospin, dal 23/11/2026 al 29/11/2026.", retries=ATTESA
    )
    assert storage_volantini.oggetti == oggetti_prima
    assert await righe(fabbrica, "SELECT id FROM job") == job_prima


async def test_lo_stesso_file_con_una_preparazione_aperta_riapre_quella(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await entra(user)
    await invia(user, FILE)
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    prima = preparazione_della_pagina(user)

    await invia(user, FILE)
    await user.should_see(marker="stato-preparazione", retries=ATTESA)

    assert preparazione_della_pagina(user) == prima
    assert len(await righe(fabbrica, "SELECT id FROM job")) == 1


async def test_il_volantino_di_un_altro_utente_non_e_un_doppione(fabbrica: Fabbrica) -> None:
    mio, altro = uuid.uuid4(), uuid.uuid4()
    for u in (mio, altro):
        await crea_profilo(fabbrica, u)
    await crea_flyer(fabbrica, altro, sha256="impronta")
    from spesometro_db import accoda

    await accoda(fabbrica, user_id=altro, tipo=TIPO_PREPARAZIONE, payload={"impronta": "impronta2"})

    assert await cerca_doppione(fabbrica, user_id=mio, impronta="impronta") is None
    assert await cerca_doppione(fabbrica, user_id=mio, impronta="impronta2") is None
    assert isinstance(
        await cerca_doppione(fabbrica, user_id=altro, impronta="impronta"), GiaSalvato
    )
    assert isinstance(
        await cerca_doppione(fabbrica, user_id=altro, impronta="impronta2"),
        PreparazioneGiaAperta,
    )
