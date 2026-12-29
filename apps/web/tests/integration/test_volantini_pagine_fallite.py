"""Pagine fallite, stato del volantino e «riprova le pagine fallite» (ticket 07)."""

from datetime import timedelta

from nicegui.testing import User
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import risposta_finta
from spesometro_web.storage import StorageFinto
from sqlalchemy import text

from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    ATTESA,
    Fabbrica,
    entra,
    esegui_tutto,
    offerta,
    righe,
    risposta_pagina,
    volantino_in_estrazione,
    worker,
)

PAGINE = "SELECT * FROM job WHERE tipo = 'estrazione_pagina_volantino' ORDER BY stato"
RIFIUTO = risposta_finta("Non posso.", motivo_arresto=MotivoArresto.RIFIUTO)


async def test_una_pagina_rifiutata_fallisce_tiene_il_file_e_si_riprova(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=2)
    w, _ = worker(fabbrica, storage_volantini, [RIFIUTO, risposta_pagina(offerta("Latte"))])
    assert await esegui_tutto(w) == 3  # due pagine e il matching

    fatta, fallita = await righe(fabbrica, PAGINE)
    assert (fatta["stato"], fallita["stato"]) == ("done", "failed")
    assert fallita["errore"].startswith("Rifiuto")
    # La pagina fallita tiene il suo file per la riprova; quella estratta non più.
    assert set(storage_volantini.oggetti) == {fallita["payload"]["percorso"]}
    # Il volantino è finito: un solo matching a fine giro, anche con una pagina fallita.
    matching = await righe(fabbrica, "SELECT stato FROM job WHERE tipo = 'matching_volantino'")
    assert [m["stato"] for m in matching] == ["done"]

    await entra(user)
    await user.open(f"/volantini/{flyer_id}")
    await user.should_see("Completato con 1 pagina fallita", retries=ATTESA)
    await user.should_see("Offerte salvate: 1")
    user.find(marker="riprova-pagine").click()
    await user.should_see("Pagine di nuovo in coda: 1", retries=ATTESA)
    await user.should_see("In lavorazione")

    [ripresa] = [p for p in await righe(fabbrica, PAGINE) if p["id"] == fallita["id"]]
    assert (ripresa["stato"], ripresa["tentativi"], ripresa["errore"]) == ("pending", 0, None)
    # Il costo del giro fallito non si perde: passa tra i tentativi, nel giorno in cui si è pagato.
    assert ripresa["risultato"] == {
        "costo_tentativi_usd": fallita["risultato"]["costo_usd"],
        "pagato_il": "2026-11-25T12:00:00Z",
    }
    [ancora_fatta] = [p for p in await righe(fabbrica, PAGINE) if p["id"] == fatta["id"]]
    assert ancora_fatta["stato"] == "done"

    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Burro"))])
    assert await esegui_tutto(w) == 2  # la pagina e un nuovo matching a fine giro
    matching = await righe(fabbrica, "SELECT stato FROM job WHERE tipo = 'matching_volantino'")
    assert [m["stato"] for m in matching] == ["done", "done"]
    await user.should_see("Offerte salvate: 2", retries=ATTESA)
    await user.should_see("Completato")
    assert storage_volantini.oggetti == {}


async def test_errore_passeggero_rimette_la_pagina_in_coda(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(fabbrica, storage_volantini, [ConnectionError("rete")])
    assert await esegui_tutto(w, massimo=1) == 1

    [pagina] = await righe(fabbrica, PAGINE)
    assert (pagina["stato"], pagina["tentativi"]) == ("pending", 1)
    assert await righe(fabbrica, "SELECT id FROM job WHERE tipo = 'matching_volantino'") == []


async def test_ultima_pagina_fallita_per_lease_scaduto_accoda_il_matching(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=2)
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Latte"))])
    assert await w.passo()  # una pagina estratta; l'altra resta aperta
    # L'altra pagina era al terzo tentativo e il lease è scaduto (il processo si era fermato).
    async with fabbrica() as session, session.begin():
        await session.execute(
            text(
                "UPDATE job SET stato = 'running', tentativi = 3, "
                "lease_scade_il = :prima WHERE tipo = 'estrazione_pagina_volantino' "
                "AND stato = 'pending'"
            ),
            {"prima": ADESSO - timedelta(minutes=1)},
        )

    assert await esegui_tutto(w) == 1  # il matching di fine volantino

    fatta, fallita = await righe(fabbrica, PAGINE)
    assert (fatta["stato"], fallita["stato"]) == ("done", "failed")
    assert "lease" in fallita["errore"]
    matching = await righe(fabbrica, "SELECT stato FROM job WHERE tipo = 'matching_volantino'")
    assert [m["stato"] for m in matching] == ["done"]


async def test_ultima_pagina_orfana_a_tentativi_esauriti_all_avvio_accoda_il_matching(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=2)
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Latte"))])
    assert await w.passo()  # una pagina estratta; l'altra resta aperta
    # L'altra pagina era al terzo tentativo quando il processo si è fermato: lease non scaduto.
    async with fabbrica() as session, session.begin():
        await session.execute(
            text(
                "UPDATE job SET stato = 'running', tentativi = 3, "
                "lease_scade_il = :dopo WHERE tipo = 'estrazione_pagina_volantino' "
                "AND stato = 'pending'"
            ),
            {"dopo": ADESSO + timedelta(minutes=4)},
        )

    await w.riaccoda_orfani()  # l'avvio del worker
    assert await esegui_tutto(w) == 1  # il matching di fine volantino

    fatta, fallita = await righe(fabbrica, PAGINE)
    assert (fatta["stato"], fallita["stato"]) == ("done", "failed")
    assert "riavvio" in fallita["errore"]
    matching = await righe(fabbrica, "SELECT stato FROM job WHERE tipo = 'matching_volantino'")
    assert [m["stato"] for m in matching] == ["done"]
