"""Pagine fallite, stato del volantino e «riprova le pagine fallite» (ticket 07)."""

import asyncio
from datetime import timedelta

from nicegui.testing import User
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import risposta_finta
from spesometro_db.volantini import riprova_pagine_fallite
from spesometro_web.storage import ErroreStorage, StorageFinto
from spesometro_web.volantini import testi
from spesometro_web.volantini.pulizie import (
    elimina_file_delle_pagine_fallite,
    esegui_pulizie_volantini,
)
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


async def _pagina_fallita(fabbrica: Fabbrica, storage: StorageFinto, *, giorni: int) -> object:
    """Un volantino caricato `giorni` fa e confermato oggi: una pagina letta, una fallita."""
    flyer_id = await volantino_in_estrazione(fabbrica, storage, pagine=2)
    w, _ = worker(fabbrica, storage, [RIFIUTO, risposta_pagina(offerta("Latte"))])
    await esegui_tutto(w)
    async with fabbrica() as session, session.begin():
        user_id = await session.scalar(text("SELECT user_id FROM flyer"))
        await session.execute(
            text(
                "INSERT INTO job (id, user_id, tipo, stato, creato_il, payload, risultato) VALUES "
                "(gen_random_uuid(), :u, 'preparazione_volantino', 'done', :quando, "
                "jsonb_build_object('file_eliminati', true), "
                "jsonb_build_object('esito', 'confermata', 'flyer_id', CAST(:f AS text)))"
            ),
            {"u": user_id, "quando": ADESSO - timedelta(days=giorni), "f": str(flyer_id)},
        )
    return flyer_id


async def _pulisci(fabbrica: Fabbrica, storage: StorageFinto) -> None:
    await esegui_pulizie_volantini(session_factory=fabbrica, storage=storage, adesso=ADESSO)


async def test_dopo_sette_giorni_dal_caricamento_il_file_va_via_e_la_pagina_lo_dice(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await _pagina_fallita(fabbrica, storage_volantini, giorni=8)

    for _ in range(2):  # ripetibile
        await _pulisci(fabbrica, storage_volantini)

    assert storage_volantini.oggetti == {}
    await entra(user)
    await user.open(f"/volantini/{flyer_id}")
    await user.should_see("Completato con 1 pagina fallita", retries=ATTESA)
    await user.should_see("il file non c'è più")
    await user.should_not_see(marker="riprova-pagine")
    [volantino] = await righe(fabbrica, "SELECT id, user_id FROM flyer")
    assert (
        await riprova_pagine_fallite(fabbrica, user_id=volantino["user_id"], flyer_id=flyer_id) == 0
    )
    # Niente in coda: né la pagina né un altro abbinamento da pagare.
    assert await righe(fabbrica, "SELECT id FROM job WHERE stato = 'pending'") == []


async def test_entro_sette_giorni_la_pagina_fallita_si_riprova(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await _pagina_fallita(fabbrica, storage_volantini, giorni=6)
    await _pulisci(fabbrica, storage_volantini)
    assert len(storage_volantini.oggetti) == 1
    [volantino] = await righe(fabbrica, "SELECT id, user_id FROM flyer")
    chi = {"user_id": volantino["user_id"], "flyer_id": flyer_id}
    assert await riprova_pagine_fallite(fabbrica, **chi) == 1


async def test_un_errore_dello_storage_lascia_la_pagina_alla_passata_dopo(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, monkeypatch
) -> None:
    await _pagina_fallita(fabbrica, storage_volantini, giorni=8)

    async def rotto(percorso: str) -> None:
        raise ErroreStorage("giù")

    with monkeypatch.context() as m:
        m.setattr(storage_volantini, "elimina", rotto)
        await _pulisci(fabbrica, storage_volantini)
    assert len(storage_volantini.oggetti) == 1
    await _pulisci(fabbrica, storage_volantini)
    assert storage_volantini.oggetti == {}


async def test_una_riprova_durante_la_pulizia_non_accoda_una_pagina_senza_file(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, monkeypatch
) -> None:
    flyer_id = await _pagina_fallita(fabbrica, storage_volantini, giorni=8)
    [volantino] = await righe(fabbrica, "SELECT id, user_id FROM flyer")
    vera = storage_volantini.elimina
    riprove: list[asyncio.Task[int]] = []

    async def con_riprova(percorso: str) -> None:
        riprove.append(
            asyncio.create_task(
                riprova_pagine_fallite(fabbrica, user_id=volantino["user_id"], flyer_id=flyer_id)
            )
        )
        await asyncio.sleep(0.3)  # la riprova arriva mentre il file sta andando via
        await vera(percorso)

    monkeypatch.setattr(storage_volantini, "elimina", con_riprova)
    pulite = await elimina_file_delle_pagine_fallite(fabbrica, storage_volantini, adesso=ADESSO)

    assert pulite == 1
    assert [await r for r in riprove] == [0]
    assert await righe(fabbrica, "SELECT id FROM job WHERE stato = 'pending'") == []


def test_senza_caricamento_non_si_propone_di_ricaricare() -> None:
    assert (
        testi.testo_senza_file(1, si_ricarica=False) == "1 pagina non letta: il file non c'è più."
    )
    acceso = testi.testo_senza_file(2, si_ricarica=True)
    assert acceso.startswith("2 pagine non lette: i file non ci sono più.")
    assert "con le offerte già salvate" in acceso
