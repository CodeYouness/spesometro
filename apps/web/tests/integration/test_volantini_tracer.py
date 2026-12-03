"""Tracer dei volantini (ticket 02): immagini → testata confermata → offerte salvate visibili."""

import hashlib
import uuid
from datetime import date

from nicegui.testing import User
from spesometro_db import accoda, crea_profilo
from spesometro_web.storage import StorageFinto

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    UID,
    Fabbrica,
    compila_testata,
    crea_flyer,
    entra,
    esegui_tutto,
    immagini,
    invia,
    offerta,
    preparazione_della_pagina,
    righe,
    risposta_pagina,
    worker,
)


async def _fino_alla_testata(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto, pagine: int = 2
) -> uuid.UUID:
    await entra(user)
    await invia(user, immagini(pagine))
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    job_id = preparazione_della_pagina(user)
    w, _ = worker(fabbrica, storage_volantini)
    assert await esegui_tutto(w) == 1
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    return job_id


async def test_immagini_confermate_diventano_flyer_con_un_job_per_pagina_e_offerte_visibili(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _fino_alla_testata(user, fabbrica, storage_volantini)
    assert await righe(fabbrica, "SELECT id FROM flyer") == []  # il Flyer nasce alla conferma
    await user.should_see("Pagine: 2")

    compila_testata(user)
    user.find(marker="conferma-testata").click()
    await user.should_see(marker="volantino-avanzamento", retries=ATTESA)
    await user.should_see("Pagine estratte: 0 su 2")

    [flyer] = await righe(fabbrica, "SELECT * FROM flyer")
    assert (flyer["catena"], flyer["numero_pagine"], flyer["incluso"]) == ("lidl", 2, True)
    assert (flyer["validita_da"], flyer["validita_a"]) == (date(2026, 11, 23), date(2026, 11, 29))
    pagine = await righe(
        fabbrica, "SELECT payload FROM job WHERE tipo = 'estrazione_pagina_volantino'"
    )
    assert sorted(p["payload"]["pagina"] for p in pagine) == [1, 2]
    [prep] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert prep["risultato"]["esito"] == "confermata"
    assert prep["risultato"]["flyer_id"] == str(flyer["id"])

    w, _ = worker(
        fabbrica,
        storage_volantini,
        [
            risposta_pagina(offerta("Latte intero", marca="Milbona"), offerta("Burro", "2.49")),
            risposta_pagina(offerta("Pane")),
        ],
    )
    assert await esegui_tutto(w) == 3  # due pagine e il matching a fine giro

    await user.should_see("Pagine estratte: 2 su 2", retries=ATTESA)
    await user.should_see("Offerte salvate: 3")
    offerte = await righe(fabbrica, "SELECT * FROM offer ORDER BY testo_grezzo")
    assert [o["testo_grezzo"] for o in offerte] == ["Burro", "Latte intero", "Pane"]
    latte = offerte[1]
    assert (latte["marca"], latte["stato"], latte["fonte"]) == ("Milbona", "auto", "volantino")
    assert (latte["fonte_id"], latte["group_id"], latte["product_id"]) == (flyer["id"], None, None)
    assert latte["validita_da"] == date(2026, 11, 23)
    # Le pagine estratte non sono più nel bucket.
    assert storage_volantini.oggetti == {}


async def test_l_impronta_e_lo_sha256_degli_sha256_delle_pagine_in_ordine_di_nome(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    file = immagini(3)
    await entra(user)
    await invia(user, list(reversed(file)))  # l'ordine è quello dei nomi, non dell'invio
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    job_id = preparazione_della_pagina(user)

    [job] = await righe(fabbrica, "SELECT payload FROM job WHERE id = :id", id=job_id)
    attesa = hashlib.sha256(
        "".join(hashlib.sha256(c).hexdigest() for _, _, c in file).encode()
    ).hexdigest()
    assert job["payload"]["impronta"] == attesa
    assert job["payload"]["pagine"] == [f"{UID}/{job_id}/pagina-{n:03d}" for n in (1, 2, 3)]
    assert storage_volantini.oggetti == {
        f"{UID}/{job_id}/pagina-{n:03d}": file[n - 1][2] for n in (1, 2, 3)
    }


async def test_preparazione_e_volantino_di_un_altro_utente_non_esistono(
    user: User, fabbrica: Fabbrica
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    prep = await accoda(fabbrica, user_id=altro, tipo="preparazione_volantino", payload={})
    flyer = await crea_flyer(fabbrica, altro)
    await entra(user)
    for percorso in (
        f"/volantini/preparazione/{prep}",
        f"/volantini/preparazione/{uuid.uuid4()}",
        f"/volantini/{flyer}",
        f"/volantini/{uuid.uuid4()}",
        "/volantini/non-un-id",
    ):
        risposta = await user.http_client.get(percorso)
        assert risposta.status_code == 404, percorso


async def test_nessun_url_del_bucket_nell_html(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _fino_alla_testata(user, fabbrica, storage_volantini)
    html = (await user.http_client.get(f"/volantini/preparazione/{job_id}")).text
    assert "storage/v1" not in html
    assert "flyers" not in html
    assert f"{UID}/{job_id}" not in html
