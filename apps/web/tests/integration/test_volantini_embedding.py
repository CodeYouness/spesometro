"""Embedding delle offerte (ticket 03 della chat): a fine `matching_volantino`, nel `Job`
`embedding_offerte` e nella pianificazione notturna. Incorporatore finto, nessuna rete."""

from datetime import UTC, date, datetime
from decimal import Decimal

from spesometro_core.provider.finto import IncorporatoreFinto
from spesometro_db.embedding import TIPO_EMBEDDING_OFFERTE, accoda_embedding
from spesometro_db.volantini import accoda_matching_se_finito
from spesometro_web.salvataggio import _pulizie
from spesometro_web.storage import StorageFinto

from apps.web.tests.integration.aiuti_volantini import (
    UID,
    Fabbrica,
    crea_gruppo,
    esegui_tutto,
    offerta,
    righe,
    risposta_pagina,
    volantino_in_estrazione,
    worker,
)

MATCHING = "SELECT * FROM job WHERE tipo = 'matching_volantino'"
CON_EMBEDDING = "SELECT testo_grezzo, embedding IS NOT NULL AS ha FROM offer ORDER BY testo_grezzo"


async def test_a_fine_matching_le_offerte_del_volantino_hanno_l_embedding(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    incorporatore = IncorporatoreFinto()
    w, _ = worker(
        fabbrica,
        storage_volantini,
        [risposta_pagina(offerta("Latte parzialmente scremato"), offerta("Tonno all'olio"))],
        incorporatore=incorporatore,
    )
    assert await esegui_tutto(w) == 2

    assert [o["ha"] for o in await righe(fabbrica, CON_EMBEDDING)] == [True, True]
    assert sorted(incorporatore.chiamate[0]) == [
        "Latte parzialmente scremato",
        "Tonno all'olio",
    ]
    [matching] = await righe(fabbrica, MATCHING)
    assert matching["stato"] == "done"
    assert matching["risultato"]["embedding_offerte"] == 2
    # Nessuna zona grigia: il costo è solo quello dell'embedding.
    assert Decimal(matching["risultato"]["costo_usd"]) > 0


async def test_la_passata_oraria_azzera_gli_embedding_e_un_nuovo_abbinamento_non_li_rimette(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    incorporatore = IncorporatoreFinto()
    letta = [risposta_pagina(offerta("Latte"))]
    w, _ = worker(fabbrica, storage_volantini, letta, incorporatore=incorporatore)
    await esegui_tutto(w)

    async def passata(adesso: datetime) -> list[bool]:
        await _pulizie(
            session_factory=fabbrica,
            storage=storage_volantini,
            storage_volantini=storage_volantini,
            adesso=adesso,
        )
        return [o["ha"] for o in await righe(fabbrica, CON_EMBEDDING)]

    # Il volantino vale fino al 29/11: le 23:30 UTC di quel giorno sono già il 30 in Italia.
    assert await passata(datetime(2026, 11, 29, 22, 30, tzinfo=UTC)) == [True]
    scaduto = datetime(2026, 11, 29, 23, 30, tzinfo=UTC)
    assert await passata(scaduto) == [False]

    assert await accoda_matching_se_finito(fabbrica, user_id=UID, flyer_id=flyer_id)
    w, _ = worker(fabbrica, storage_volantini, incorporatore=incorporatore, adesso=scaduto)
    assert await esegui_tutto(w) == 1
    assert [o["ha"] for o in await righe(fabbrica, CON_EMBEDDING)] == [False]
    assert len(incorporatore.chiamate) == 1


async def test_un_errore_dell_embedding_non_fa_fallire_il_matching(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(
        fabbrica,
        storage_volantini,
        [risposta_pagina(offerta("Tonno all'olio"))],
        incorporatore=IncorporatoreFinto(errore=ValueError("servizio")),
    )
    assert await esegui_tutto(w) == 2

    [matching] = await righe(fabbrica, MATCHING)
    assert matching["stato"] == "done"
    assert "embedding_offerte" not in matching["risultato"]
    assert [o["ha"] for o in await righe(fabbrica, CON_EMBEDDING)] == [False]


async def test_job_embedding_offerte_incorpora_le_valide_e_salva_il_costo(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Tonno all'olio"))])
    assert await esegui_tutto(w) == 2  # senza incorporatore: nessun embedding
    assert [o["ha"] for o in await righe(fabbrica, CON_EMBEDDING)] == [False]
    async with fabbrica() as session, session.begin():
        await accoda_embedding(session, user_id=UID)

    w, _ = worker(fabbrica, storage_volantini, incorporatore=IncorporatoreFinto())
    assert await esegui_tutto(w) == 1

    [job] = await righe(fabbrica, "SELECT * FROM job WHERE tipo = :t", t=TIPO_EMBEDDING_OFFERTE)
    assert job["stato"] == "done"
    assert job["risultato"]["offerte"] == 1
    assert Decimal(job["risultato"]["costo_usd"]) > 0
    assert [o["ha"] for o in await righe(fabbrica, CON_EMBEDDING)] == [True]


async def test_errore_passeggero_rimette_in_coda_il_job_di_embedding(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Tonno all'olio"))])
    await esegui_tutto(w)
    async with fabbrica() as session, session.begin():
        await accoda_embedding(session, user_id=UID)

    w, _ = worker(
        fabbrica, storage_volantini, incorporatore=IncorporatoreFinto(errore=ConnectionError())
    )
    await esegui_tutto(w)

    [job] = await righe(fabbrica, "SELECT * FROM job WHERE tipo = :t", t=TIPO_EMBEDDING_OFFERTE)
    assert (job["stato"], job["tentativi"]) == ("pending", 1)


async def test_la_pianificazione_accoda_l_embedding_solo_con_l_incorporatore(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(fabbrica, storage_volantini, [risposta_pagina(offerta("Tonno all'olio"))])
    await esegui_tutto(w)
    oggi = date(2026, 11, 25)  # come in nicegui_main

    await w._pianificazione(giorno=oggi)  # senza incorporatore
    assert (
        await righe(fabbrica, "SELECT 1 FROM job WHERE tipo = :t", t=TIPO_EMBEDDING_OFFERTE) == []
    )

    w, _ = worker(fabbrica, storage_volantini, incorporatore=IncorporatoreFinto())
    await w._pianificazione(giorno=oggi)
    await w._pianificazione(giorno=oggi)
    assert (
        len(await righe(fabbrica, "SELECT 1 FROM job WHERE tipo = :t", t=TIPO_EMBEDDING_OFFERTE))
        == 1
    )
