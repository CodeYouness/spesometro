"""Dalla pagina all'`Offer` (ticket 06): prezzo unitario, validità, scartate, idempotenza."""

from datetime import date
from decimal import Decimal

from nicegui.testing import User
from spesometro_web.storage import StorageFinto
from sqlalchemy import text

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    UID,
    Fabbrica,
    entra,
    esegui_tutto,
    offerta,
    pagina_sintetica,
    righe,
    risposta_pagina,
    volantino_in_estrazione,
    worker,
)


async def test_offerte_salvate_con_prezzo_unitario_derivato_validita_e_scartate(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = worker(
        fabbrica,
        storage_volantini,
        [
            risposta_pagina(
                offerta("Olio", "5.99", confezione_quantita="0.75", confezione_unita="L"),
                offerta("Mele", "1.99", validita_da="2026-11-26"),
                offerta(
                    "Pasta 2x",
                    "0.89",
                    condizione="multi_acquisto",
                    quantita_minima=2,
                    confezione_quantita="0.5",
                    confezione_unita="kg",
                ),
                offerta("Televisore", "899.00"),  # oltre i limiti dello schema: scartata
            )
        ],
    )
    assert await esegui_tutto(w) == 2  # la pagina e il matching a fine giro

    offerte = {o["testo_grezzo"]: o for o in await righe(fabbrica, "SELECT * FROM offer")}
    assert set(offerte) == {"Olio", "Mele", "Pasta 2x"}
    assert (offerte["Olio"]["prezzo_unitario"], offerte["Olio"]["unita"]) == (
        Decimal("7.9867"),
        "L",
    )
    assert (offerte["Mele"]["validita_da"], offerte["Mele"]["validita_a"]) == (
        date(2026, 11, 26),
        date(2026, 11, 29),
    )
    assert offerte["Pasta 2x"]["prezzo_unitario"] is None
    [pagina] = await righe(
        fabbrica, "SELECT risultato FROM job WHERE tipo = 'estrazione_pagina_volantino'"
    )
    assert pagina["risultato"]["offerte_salvate"] == 3
    assert pagina["risultato"]["scartate_per_motivo"] == {"non_valida": 1}

    await entra(user)
    await user.open(f"/volantini/{flyer_id}")
    await user.should_see("Offerte salvate: 3", retries=ATTESA)
    await user.should_see("1 offerta scartata (dati fuori dai limiti: 1)")


async def test_rieseguire_la_stessa_pagina_non_raddoppia_le_offerte(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=2)
    w, _ = worker(
        fabbrica,
        storage_volantini,
        # Stessa risposta per le due pagine: l'ordine in cui il worker le prende non conta.
        [risposta_pagina(offerta("Latte"), offerta("Burro"))] * 2,
    )
    assert await esegui_tutto(w) == 3  # due pagine e il matching

    # Un secondo tentativo della pagina 1 (es. lease scaduta dopo la scrittura).
    [prima] = await righe(
        fabbrica,
        "SELECT id, payload FROM job WHERE tipo = 'estrazione_pagina_volantino' "
        "AND (payload->>'pagina')::int = 1",
    )
    await storage_volantini.carica(prima["payload"]["percorso"], pagina_sintetica(1), "image/png")
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET stato = 'pending', risultato = NULL WHERE id = :id"),
            {"id": prima["id"]},
        )
    di_nuovo = [risposta_pagina(offerta("Latte"), offerta("Burro"))]
    w, _ = worker(fabbrica, storage_volantini, di_nuovo)
    assert await esegui_tutto(w) == 2  # la pagina e un nuovo matching

    offerte = await righe(
        fabbrica,
        "SELECT pagina, testo_grezzo FROM offer WHERE user_id = :u AND flyer_id = :f "
        "ORDER BY pagina, testo_grezzo",
        u=UID,
        f=flyer_id,
    )
    assert [(o["pagina"], o["testo_grezzo"]) for o in offerte] == [
        (1, "Burro"),
        (1, "Latte"),
        (2, "Burro"),
        (2, "Latte"),
    ]
