"""Riuso della lettura dei volantini dall'interfaccia (ADR 0036): casi 12–13 dell'esame.

Il caso 14 (il doppione resta per utente) è
`test_volantini_doppione.py::test_il_volantino_di_un_altro_utente_non_e_un_doppione`, invariato.

Un altro account ha già letto lo stesso PDF (sintetico) con la stessa catena e le stesse date:
la conferma copia le sue offerte, non accoda pagine e non consuma la quota della demo.
"""

import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal

import pytest
from nicegui import app as nicegui_app
from nicegui.testing import User
from spesometro_core.offerte_volantino import impronta_pdf
from spesometro_core.provider.finto import IncorporatoreFinto
from spesometro_db import crea_profilo
from spesometro_db.models import Job, Offer
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert

from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    ATTESA,
    UID,
    Fabbrica,
    compila_testata,
    crea_flyer,
    crea_gruppo,
    entra,
    esegui_tutto,
    invia,
    pdf_sintetico,
    righe,
    worker,
)

ALTRO = uuid.UUID("99999999-8888-7777-6666-555555555555")
PDF = pdf_sintetico(2)
FILE = [("volantino.pdf", "application/pdf", PDF)]
# Le date di `compila_testata`.
DA, A = date(2026, 11, 23), date(2026, 11, 29)


@pytest.fixture
def account_demo() -> Iterator[None]:
    nicegui_app.state.demo_user_id_di_test = UID
    yield
    del nicegui_app.state.demo_user_id_di_test


async def donatore(fabbrica: Fabbrica, *, impronta: str, offerte: int = 2) -> uuid.UUID:
    """Il volantino dell'altro account, letto per intero: nessun `Job` di pagina aperto."""
    await crea_profilo(fabbrica, ALTRO)
    flyer_id = await crea_flyer(
        fabbrica, ALTRO, sha256=impronta, validita_da=DA, validita_a=A, numero_pagine=2
    )
    testi = ["Latte parzialmente scremato", "Tonno all'olio", "Pane", "Burro", "Riso"][:offerte]
    async with fabbrica() as session, session.begin():
        for numero, testo in enumerate(testi, start=1):
            await session.execute(
                insert(Offer).values(
                    user_id=ALTRO,
                    flyer_id=flyer_id,
                    pagina=numero,
                    testo_grezzo=testo,
                    prezzo_confezione=Decimal("1.29"),
                    validita_da=DA,
                    validita_a=A,
                    fonte="volantino",
                    fonte_id=flyer_id,
                )
            )
    return flyer_id


async def _carica_e_prepara(user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto) -> int:
    """Caricamento, preparazione col worker; restituisce le chiamate al provider di visione."""
    await entra(user)
    await invia(user, FILE)
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    w, provider = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    return len(provider.chiamate)


# 12 ------------------------------------------------------------------------------------------


async def test_lo_stesso_pdf_letto_da_un_altro_account_si_riusa(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await donatore(fabbrica, impronta=impronta_pdf(PDF))
    latte = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    prima = await righe(fabbrica, "SELECT * FROM offer WHERE user_id = :u ORDER BY id", u=ALTRO)

    chiamate = await _carica_e_prepara(user, fabbrica, storage_volantini)
    compila_testata(user)
    user.find(marker="conferma-testata").click()

    await user.should_see("Offerte salvate: 2", retries=ATTESA)
    await user.should_see("Offerte riusate da una lettura già fatta: 2 (nessuna pagina riletta)")
    await user.should_not_see(marker="volantino-avanzamento")
    assert chiamate == 1  # solo la testata
    assert storage_volantini.oggetti == {}
    assert (
        await righe(
            fabbrica,
            "SELECT id FROM job WHERE user_id = :u AND tipo = 'estrazione_pagina_volantino'",
            u=UID,
        )
        == []
    )

    w, provider = worker(fabbrica, storage_volantini, incorporatore=IncorporatoreFinto())
    assert await esegui_tutto(w) == 1  # il matching_volantino, con l'embedding a fine giro
    assert provider.chiamate == []
    mie = await righe(
        fabbrica,
        "SELECT testo_grezzo, group_id, embedding IS NOT NULL AS ha FROM offer "
        "WHERE user_id = :u ORDER BY testo_grezzo",
        u=UID,
    )
    assert [(o["testo_grezzo"], o["group_id"], o["ha"]) for o in mie] == [
        ("Latte parzialmente scremato", latte, True),
        ("Tonno all'olio", None, True),
    ]
    assert (
        await righe(fabbrica, "SELECT * FROM offer WHERE user_id = :u ORDER BY id", u=ALTRO)
        == prima
    )


# 13 ------------------------------------------------------------------------------------------


async def _quota_quasi_piena(fabbrica: Fabbrica) -> None:
    """28 lavori della quota oggi (un'ora fa): la demo ne ha ancora 2."""
    await crea_profilo(fabbrica, UID)
    async with fabbrica() as session, session.begin():
        for _ in range(28):
            await session.execute(
                insert(Job).values(
                    user_id=UID,
                    tipo="estrazione_scontrino",
                    payload={},
                    stato="done",
                    creato_il=ADESSO - timedelta(hours=1),
                )
            )


async def test_demo_vicina_al_tetto_conferma_un_volantino_riusabile(
    account_demo: None, user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    pdf = pdf_sintetico(5)
    await donatore(fabbrica, impronta=impronta_pdf(pdf), offerte=5)
    await entra(user)
    await invia(user, [("volantino.pdf", "application/pdf", pdf)])
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    w, _ = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)
    await _quota_quasi_piena(fabbrica)
    await user.should_see(marker="conferma-testata", retries=ATTESA)

    compila_testata(user)
    user.find(marker="conferma-testata").click()

    await user.should_see("Offerte salvate: 5", retries=ATTESA)


async def test_demo_vicina_al_tetto_senza_donatore_e_respinta(
    account_demo: None, user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    pdf = pdf_sintetico(5)
    await entra(user)
    await invia(user, [("volantino.pdf", "application/pdf", pdf)])
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    w, _ = worker(fabbrica, storage_volantini)
    await esegui_tutto(w)
    await _quota_quasi_piena(fabbrica)
    await user.should_see(marker="conferma-testata", retries=ATTESA)

    compila_testata(user)
    user.find(marker="conferma-testata").click()

    await user.should_see(
        "L'account demo ha usato i 30 lavori di oggi (questo ne chiede 5). Riprova domani.",
        retries=ATTESA,
    )
    assert await righe(fabbrica, "SELECT id FROM flyer WHERE user_id = :u", u=UID) == []
