"""Abbinamento delle offerte ai gruppi a fine estrazione (ticket 08)."""

from decimal import Decimal

from nicegui.testing import User
from spesometro_core.provider.finto import risposta_finta
from spesometro_web.storage import StorageFinto

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    Fabbrica,
    crea_gruppo,
    entra,
    esegui_tutto,
    offerta,
    righe,
    risposta_pagina,
    volantino_in_estrazione,
    worker,
)

MATCHING = "SELECT * FROM job WHERE tipo = 'matching_volantino'"


async def test_a_fine_estrazione_le_offerte_si_abbinano_ai_gruppi(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, provider = worker(
        fabbrica,
        storage_volantini,
        [
            risposta_pagina(
                offerta("Latte parzialmente scremato"),
                offerta("Latte parz. scremato"),
                offerta("Detersivo lavatrice"),
            )
        ],
        risposte_testo=[
            risposta_finta({"offerte": [{"offerta": 1, "gruppo_id": "g1", "confidenza": 0.75}]})
        ],
    )
    assert await esegui_tutto(w) == 2

    offerte = {o["testo_grezzo"]: o for o in await righe(fabbrica, "SELECT * FROM offer")}
    assert offerte["Latte parzialmente scremato"]["group_id"] == gruppo
    assert offerte["Latte parz. scremato"]["group_id"] == gruppo
    assert offerte["Latte parz. scremato"]["confidenza"] == Decimal("0.750")
    assert offerte["Detersivo lavatrice"]["group_id"] is None
    [matching] = await righe(fabbrica, MATCHING)
    risultato = matching["risultato"]
    assert matching["stato"] == "done"
    assert risultato["offerte_per_passo"] == {"alias": 0, "trigrammi": 1, "modello": 1}
    assert (risultato["non_mappate"], risultato["versione_prompt"]) == (1, "matching-offerte-v1")
    assert Decimal(risultato["costo_usd"]) > 0
    # Nessun prodotto, gruppo o alias nato dal volantino.
    [catalogo] = await righe(
        fabbrica,
        "SELECT (SELECT count(*) FROM product) p, (SELECT count(*) FROM product_group) g, "
        "(SELECT count(*) FROM product_alias) a",
    )
    assert (catalogo["p"], catalogo["g"], catalogo["a"]) == (0, 1, 0)

    await entra(user)
    await user.open(f"/volantini/{flyer_id}")
    await user.should_see("Offerte abbinate ai tuoi gruppi: 2", retries=ATTESA)


async def test_errore_passeggero_del_modello_rimette_il_matching_in_coda(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(
        fabbrica,
        storage_volantini,
        [risposta_pagina(offerta("Latte parz. scremato"))],
        risposte_testo=[ConnectionError("rete")],
    )
    assert await esegui_tutto(w) == 2

    [matching] = await righe(fabbrica, MATCHING)
    assert (matching["stato"], matching["tentativi"]) == ("pending", 1)
    [o] = await righe(fabbrica, "SELECT group_id FROM offer")
    assert o["group_id"] is None
