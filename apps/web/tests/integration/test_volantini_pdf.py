"""PDF rasterizzato e file respinti (ticket 03)."""

import io

from nicegui.testing import User
from PIL import Image
from spesometro_web.storage import ErroreStorage, StorageFinto

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    UID,
    Fabbrica,
    entra,
    esegui_tutto,
    invia,
    pagina_sintetica,
    pdf_sintetico,
    preparazione_della_pagina,
    righe,
    worker,
)


async def _carica_pdf(user: User, pdf: bytes) -> None:
    await entra(user)
    await invia(user, [("volantino.pdf", "application/pdf", pdf)])
    await user.should_see(marker="stato-preparazione", retries=ATTESA)


async def test_pdf_di_tre_pagine_diventa_tre_jpeg_e_il_pdf_esce_dal_bucket(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    pdf = pdf_sintetico(3)
    await _carica_pdf(user, pdf)
    job_id = preparazione_della_pagina(user)
    assert storage_volantini.oggetti == {f"{UID}/{job_id}/originale.pdf": pdf}

    w, _ = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)

    await user.should_see("Pagine: 3", retries=ATTESA)
    attesi = [f"{UID}/{job_id}/pagina-{n:03d}" for n in (1, 2, 3)]
    assert sorted(storage_volantini.oggetti) == attesi
    for percorso in attesi:
        with Image.open(io.BytesIO(storage_volantini.oggetti[percorso])) as pagina:
            assert pagina.format == "JPEG"
            assert max(pagina.size) == 1540
    [job] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["pagine"] == attesi


async def test_pdf_di_61_pagine_respinto_senza_troncare_e_senza_file_rimasti(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _carica_pdf(user, pdf_sintetico(61, lato=60))
    w, _ = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)

    await user.should_see("Volantino respinto: più di 60 pagine (61).", retries=ATTESA)
    assert storage_volantini.oggetti == {}


async def test_pdf_illeggibile_fallisce_la_preparazione(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _carica_pdf(user, b"%PDF-1.4\nrotto")
    w, _ = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)

    await user.should_see("Preparazione non riuscita: riprova il caricamento.", retries=ATTESA)
    [job] = await righe(fabbrica, "SELECT stato, errore FROM job")
    assert (job["stato"], job["errore"]) == ("failed", "ErrorePdf: PDF illeggibile")
    assert storage_volantini.oggetti == {}


async def test_file_respinto_all_upload_non_lascia_storage_ne_job(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await entra(user)
    await invia(
        user,
        [
            ("v.pdf", "application/pdf", pdf_sintetico(1)),
            ("p.png", "image/png", pagina_sintetica(1)),
        ],
    )
    await user.should_see("Carica un solo PDF oppure solo immagini, non entrambi.", retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM job") == []
    assert storage_volantini.oggetti == {}


async def test_errore_dello_storage_a_meta_rasterizzazione_non_lascia_pagine(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    pdf = pdf_sintetico(3, lato=60)
    await _carica_pdf(user, pdf)
    job_id = preparazione_della_pagina(user)
    carica = storage_volantini.carica

    async def carica_rotta(percorso: str, contenuto: bytes, content_type: str) -> None:
        if percorso.endswith("pagina-002"):
            raise ErroreStorage("Storage: carica non riuscita (HTTP 503)")
        await carica(percorso, contenuto, content_type)

    storage_volantini.carica = carica_rotta  # type: ignore[method-assign]
    w, _ = worker(fabbrica, storage_volantini)
    await w.passo()

    [job] = await righe(fabbrica, "SELECT stato FROM job WHERE id = :id", id=job_id)
    assert job["stato"] == "pending"
    assert storage_volantini.oggetti == {f"{UID}/{job_id}/originale.pdf": pdf}
