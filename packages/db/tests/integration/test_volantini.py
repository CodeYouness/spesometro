"""Volantini nel database: conferma, offerte delle pagine, matching a fine giro, eliminazione."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Catena, TipoVolantino, UnitaBase
from spesometro_core.testata_volantino import TestataConfermata
from spesometro_core.volantino import OffertaVolantino
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.coda import accoda, completa, prendi_prossimo
from spesometro_db.volantini import (
    TIPO_MATCHING_VOLANTINO,
    TIPO_PAGINA,
    TIPO_PREPARAZIONE,
    Confermato,
    GiaSalvato,
    NonConfermabile,
    accoda_matching_se_finito,
    completa_pagina,
    conferma_testata,
    elimina_volantino,
)
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from packages.db.tests.integration.dati_volantini import leggi_pagina

Fabbrica = async_sessionmaker[AsyncSession]
ADESSO = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
TESTATA = TestataConfermata(
    catena=Catena.LIDL,
    insegna=None,
    validita_da=date(2026, 12, 1),
    validita_a=date(2026, 12, 7),
    tipo=TipoVolantino.SETTIMANALE,
    incluso=True,
    url_origine="https://esempio.it/v",
)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings())


async def preparazione_da_confermare(
    fabbrica: Fabbrica, user_id: uuid.UUID, *, impronta: str = "abc", pagine: int = 2
) -> uuid.UUID:
    """Un `Job` di preparazione `done` con la testata da confermare."""
    job_id = await accoda(
        fabbrica, user_id=user_id, tipo=TIPO_PREPARAZIONE, payload={"impronta": impronta}
    )
    preso = await prendi_prossimo(fabbrica, [TIPO_PREPARAZIONE], adesso=ADESSO)
    assert preso is not None and preso.id == job_id
    percorsi = [f"{user_id}/{job_id}/pagina-{n:03d}" for n in range(1, pagine + 1)]
    await completa(
        fabbrica,
        job_id,
        {"esito": "da_confermare", "pagine": percorsi, "numero_pagine": pagine, "testata": None},
    )
    return job_id


async def volantino_confermato(
    fabbrica: Fabbrica, user_id: uuid.UUID, *, pagine: int = 2, impronta: str = "abc"
) -> uuid.UUID:
    job_id = await preparazione_da_confermare(fabbrica, user_id, impronta=impronta, pagine=pagine)
    esito = await conferma_testata(fabbrica, user_id=user_id, job_id=job_id, testata=TESTATA)
    assert isinstance(esito, Confermato)
    return esito.flyer_id


def offerta(testo: str = "Latte", prezzo: str = "1.29", **campi: Any) -> OffertaVolantino:
    base = {"testo_grezzo": testo, "prezzo_confezione": Decimal(prezzo), "condizione": "nessuna"}
    return OffertaVolantino.model_validate(base | campi)


# --- Conferma (ticket 02, 04, 05) ------------------------------------------------------------


async def test_conferma_crea_flyer_e_un_job_per_pagina_nella_stessa_transazione(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await preparazione_da_confermare(fabbrica, utente, pagine=3)

    esito = await conferma_testata(fabbrica, user_id=utente, job_id=job_id, testata=TESTATA)

    assert isinstance(esito, Confermato) and esito.pagine_da_eliminare == ()
    [flyer] = await _righe(fabbrica, "SELECT * FROM flyer")
    assert (flyer["sha256"], flyer["numero_pagine"], flyer["url_origine"]) == (
        "abc",
        3,
        "https://esempio.it/v",
    )
    pagine = await _righe(
        fabbrica,
        "SELECT payload FROM job WHERE tipo = :t ORDER BY payload->>'pagina'",
        t=TIPO_PAGINA,
    )
    assert [p["payload"]["pagina"] for p in pagine] == [1, 2, 3]
    assert {p["payload"]["flyer_id"] for p in pagine} == {str(esito.flyer_id)}
    # Una seconda conferma non trova più la testata da confermare.
    assert isinstance(
        await conferma_testata(fabbrica, user_id=utente, job_id=job_id, testata=TESTATA),
        NonConfermabile,
    )


async def test_conferma_non_inclusa_non_accoda_pagine_e_restituisce_i_file(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await preparazione_da_confermare(fabbrica, utente)
    testata = replace(TESTATA, incluso=False)
    esito = await conferma_testata(fabbrica, user_id=utente, job_id=job_id, testata=testata)

    assert isinstance(esito, Confermato)
    assert len(esito.pagine_da_eliminare) == 2
    assert await _righe(fabbrica, "SELECT id FROM job WHERE tipo = :t", t=TIPO_PAGINA) == []


async def test_conferma_di_un_volantino_gia_salvato_non_scrive_nulla(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await volantino_confermato(fabbrica, utente, impronta="stessa")
    seconda = await preparazione_da_confermare(fabbrica, utente, impronta="stessa")

    esito = await conferma_testata(fabbrica, user_id=utente, job_id=seconda, testata=TESTATA)

    assert isinstance(esito, GiaSalvato) and esito.volantino.catena == "lidl"
    assert len(await _righe(fabbrica, "SELECT id FROM flyer")) == 1


async def test_la_preparazione_di_un_altro_utente_non_si_conferma(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    job_id = await preparazione_da_confermare(fabbrica, altro)
    assert isinstance(
        await conferma_testata(fabbrica, user_id=utente, job_id=job_id, testata=TESTATA),
        NonConfermabile,
    )
    assert await _righe(fabbrica, "SELECT id FROM flyer") == []


# --- Offerte della pagina (ticket 06) ---------------------------------------------------------


async def test_salvare_due_volte_la_stessa_pagina_riscrive_solo_quella(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    flyer_id = await volantino_confermato(fabbrica, utente)
    for pagina, testi in ((1, ["Latte", "Burro"]), (2, ["Pane"])):
        await leggi_pagina(fabbrica, flyer_id, pagina, [offerta(t) for t in testi])

    await leggi_pagina(fabbrica, flyer_id, 1, [offerta("Yogurt")])

    [prima] = await _righe(
        fabbrica,
        "SELECT risultato FROM job WHERE tipo = :t AND payload->>'pagina' = '1'",
        t=TIPO_PAGINA,
    )
    assert prima["risultato"]["offerte_salvate"] == 1
    righe = await _righe(fabbrica, "SELECT pagina, testo_grezzo FROM offer ORDER BY pagina")
    assert [(r["pagina"], r["testo_grezzo"]) for r in righe] == [(1, "Yogurt"), (2, "Pane")]


async def test_offerte_con_prezzo_unitario_derivato_e_validita_del_volantino(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    flyer_id = await volantino_confermato(fabbrica, utente)
    riso = offerta("Riso", "2.40", confezione_quantita=Decimal("1"), confezione_unita=UnitaBase.KG)
    await leggi_pagina(fabbrica, flyer_id, 1, [riso])
    [riga] = await _righe(fabbrica, "SELECT * FROM offer")
    assert (riga["prezzo_unitario"], riga["unita"]) == (Decimal("2.4000"), "kg")
    assert (riga["validita_da"], riga["validita_a"]) == (TESTATA.validita_da, TESTATA.validita_a)
    assert (riga["fonte"], riga["fonte_id"], riga["stato"]) == ("volantino", flyer_id, "auto")


async def test_offerte_di_un_volantino_eliminato_non_si_scrivono(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    flyer_id = await volantino_confermato(fabbrica, utente)
    in_lettura = await prendi_prossimo(fabbrica, [TIPO_PAGINA], adesso=ADESSO)
    assert in_lettura is not None
    assert await elimina_volantino(fabbrica, user_id=utente, flyer_id=flyer_id) is not None

    assert not await completa_pagina(
        fabbrica, in_lettura, flyer_id=flyer_id, pagina=1, offerte=[offerta()], risultato={}
    )

    assert await _righe(fabbrica, "SELECT id FROM offer") == []


async def test_pagina_riprovata_durante_un_matching_in_corso_ne_accoda_un_altro(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    flyer_id = await volantino_confermato(fabbrica, utente, pagine=1)
    pagina = await prendi_prossimo(fabbrica, [TIPO_PAGINA], adesso=ADESSO)
    assert pagina is not None
    await completa(fabbrica, pagina.id, {})
    finito = {"user_id": utente, "flyer_id": flyer_id}
    assert await accoda_matching_se_finito(fabbrica, **finito)
    # Il matching parte e legge le offerte; intanto una pagina riprovata finisce: il matching
    # in corso non vede le sue offerte, quindi ne serve un altro.
    assert await prendi_prossimo(fabbrica, [TIPO_MATCHING_VOLANTINO], adesso=ADESSO)
    assert await accoda_matching_se_finito(fabbrica, **finito)
    # Uno in attesa basta.
    assert not await accoda_matching_se_finito(fabbrica, **finito)
    stati = await _righe(
        fabbrica, "SELECT stato FROM job WHERE tipo = 'matching_volantino' ORDER BY stato"
    )
    assert [r["stato"] for r in stati] == ["pending", "running"]


async def test_un_volantino_sparito_senza_i_suoi_job_chiude_la_pagina_senza_offerte(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    flyer_id = await volantino_confermato(fabbrica, utente, pagine=1)
    async with fabbrica() as session, session.begin():
        await session.execute(text("DELETE FROM flyer WHERE id = :id"), {"id": flyer_id})

    await leggi_pagina(fabbrica, flyer_id, 1, [offerta()])

    [pagina] = await _righe(fabbrica, "SELECT * FROM job WHERE tipo = :t", t=TIPO_PAGINA)
    assert pagina["stato"] == "done"
    assert pagina["risultato"] == {"offerte_salvate": 0, "volantino_eliminato": True}
    assert await _righe(fabbrica, "SELECT id FROM offer") == []
    assert await _righe(fabbrica, "SELECT id FROM job WHERE tipo = 'matching_volantino'") == []
