"""Elenco `/volantini`, volantini nella home ed eliminazione del volantino (ticket 11)."""

from nicegui.testing import User
from spesometro_web.storage import StorageFinto

from apps.web.tests.integration.aiuti_volantini import (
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
    volantino_in_estrazione,
    worker,
)


async def test_home_con_una_preparazione_da_confermare_e_un_volantino_in_lavorazione(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await entra(user)
    await invia(user, immagini(1))
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    job_id = preparazione_della_pagina(user)
    w, _ = worker(fabbrica, storage_volantini)
    assert await w.passo()
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    # Un altro volantino con le pagine ancora in coda.
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=2)

    await user.open("/")
    await user.should_see(marker="preparazione-aperta", retries=ATTESA)
    await user.should_see("Volantino: testata da confermare (1 pagina)")
    link = user.find(marker="preparazione-aperta").elements.pop()
    assert link.props["href"] == f"/volantini/preparazione/{job_id}"
    await user.should_see(marker="volantino-in-lavorazione")
    await user.should_see("Lidl, dal 23/11/2026 al 29/11/2026: Pagine estratte: 0 su 2")
    link = user.find(marker="volantino-in-lavorazione").elements.pop()
    assert link.props["href"] == f"/volantini/{flyer_id}"


async def test_elenco_dei_volantini_con_stato_e_offerte(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("A"), offerta("B"))])
    assert await esegui_tutto(w) == 2

    await entra(user)
    await user.open("/volantini")
    await user.should_see(marker=f"volantino-{flyer_id}", retries=ATTESA)
    await user.should_see("Lidl, dal 23/11/2026 al 29/11/2026: Completato, 2 offerte")
    await user.should_not_see(marker="preparazione-aperta")


async def test_elenco_vuoto(user: User, fabbrica: Fabbrica) -> None:
    await entra(user)
    await user.open("/volantini")
    await user.should_see(marker="volantini-vuoti", retries=ATTESA)


async def test_eliminare_il_volantino_toglie_tutto_e_lo_stesso_file_si_ricarica(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    file = immagini(2)
    await entra(user)
    await invia(user, file)
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    w, _ = worker(fabbrica, storage_volantini)
    assert await w.passo()
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    compila_testata(user)
    user.find(marker="conferma-testata").click()
    await user.should_see(marker="volantino-avanzamento", retries=ATTESA)
    # Una pagina estratta, l'altra ancora in coda col suo file.
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Latte"))])
    assert await w.passo()
    assert len(storage_volantini.oggetti) == 1

    user.find(marker="elimina-volantino").click()
    user.find(marker="conferma-eliminazione").click()
    await user.should_see(marker="volantini-vuoti", retries=ATTESA)

    assert await righe(fabbrica, "SELECT id FROM flyer") == []
    assert await righe(fabbrica, "SELECT id FROM offer") == []
    aperti = await righe(fabbrica, "SELECT id FROM job WHERE stato IN ('pending', 'running')")
    assert aperti == []
    assert storage_volantini.oggetti == {}

    # Lo stesso file si ricarica: nessun doppione.
    await invia(user, file)
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
