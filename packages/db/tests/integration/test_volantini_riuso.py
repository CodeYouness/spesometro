"""Riuso della lettura dei volantini tra account (ADR 0036): copia delle offerte alla conferma.

Casi 1–11 dell'esame (`.scratch/volantini-condivisi/esame.md` §4.5).
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Catena
from spesometro_core.provider.finto import vettore_finto
from spesometro_db import create_engine, create_session_factory
from spesometro_db.coda import completa, prendi_prossimo
from spesometro_db.models import Flyer, Offer
from spesometro_db.volantini import (
    CHIAVE_OFFERTE_RIUSATE,
    COLONNE_OFFERTA_COPIATE,
    COLONNE_OFFERTA_ESCLUSE,
    TIPO_MATCHING_VOLANTINO,
    TIPO_PAGINA,
    Confermato,
    GiaSalvato,
    conferma_testata,
    riuso_previsto,
    salva_offerte_pagina,
    stacca_offerta,
    volantini_dell_utente,
)
from sqlalchemy import RowMapping, insert, text, update

from packages.db.tests.integration.dati_magazzino import Fabbrica, gruppo, utente
from packages.db.tests.integration.dati_volantini import offerta as offerta_diretta
from packages.db.tests.integration.test_volantini import (
    ADESSO,
    TESTATA,
    offerta,
    preparazione_da_confermare,
    volantino_confermato,
)

IMPRONTA = "stesso-file"


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings())


async def _chiudi_pagine(fabbrica: Fabbrica) -> None:
    """Porta a `done` tutti i `Job` di pagina in coda."""
    while (preso := await prendi_prossimo(fabbrica, [TIPO_PAGINA], adesso=ADESSO)) is not None:
        await completa(fabbrica, preso.id, {})


async def _righe_scrivi(fabbrica: Fabbrica, query: str, **parametri: Any) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(text(query), parametri)


async def donatore_letto(
    fabbrica: Fabbrica, user_id: uuid.UUID, *, impronta: str = IMPRONTA
) -> uuid.UUID:
    """Un volantino di `user_id` letto per intero dalla strada normale: due pagine estratte,
    tre offerte (una senza date, che eredita quelle del `Flyer`)."""
    flyer_id = await volantino_confermato(fabbrica, user_id, pagine=2, impronta=impronta)
    await salva_offerte_pagina(
        fabbrica,
        user_id=user_id,
        flyer_id=flyer_id,
        pagina=1,
        offerte=[
            offerta(
                "Latte UHT",
                "0.99",
                marca="Milbona",
                confezione_quantita=Decimal("1"),
                confezione_unita="L",
                prezzo_barrato=Decimal("1.29"),
            ),
            offerta("Burro", "1.79", condizione="carta_fedelta"),
        ],
    )
    await salva_offerte_pagina(
        fabbrica,
        user_id=user_id,
        flyer_id=flyer_id,
        pagina=2,
        offerte=[offerta("Acqua 6x1,5 L", "1.50", condizione="multi_acquisto", quantita_minima=2)],
    )
    await _chiudi_pagine(fabbrica)
    return flyer_id


async def _conferma(
    fabbrica: Fabbrica, user_id: uuid.UUID, *, pagine: int = 3, testata=TESTATA
) -> tuple[uuid.UUID, Any]:
    job_id = await preparazione_da_confermare(fabbrica, user_id, impronta=IMPRONTA, pagine=pagine)
    return job_id, await conferma_testata(fabbrica, user_id=user_id, job_id=job_id, testata=testata)


async def _job(fabbrica: Fabbrica, user_id: uuid.UUID, tipo: str) -> list[RowMapping]:
    return await _righe(
        fabbrica, "SELECT * FROM job WHERE user_id = :u AND tipo = :t", u=user_id, t=tipo
    )


async def _offerte(fabbrica: Fabbrica, user_id: uuid.UUID) -> list[RowMapping]:
    return await _righe(
        fabbrica,
        "SELECT * FROM offer WHERE user_id = :u ORDER BY pagina, testo_grezzo",
        u=user_id,
    )


async def _strada_normale(fabbrica: Fabbrica, user_id: uuid.UUID, esito: Any) -> None:
    assert isinstance(esito, Confermato) and esito.pagine_da_eliminare == ()
    assert len(await _job(fabbrica, user_id, TIPO_PAGINA)) == 3
    assert await _offerte(fabbrica, user_id) == []
    assert await _job(fabbrica, user_id, TIPO_MATCHING_VOLANTINO) == []


# 1 -------------------------------------------------------------------------------------------


async def test_donatore_completo_copia_le_offerte_senza_job_di_pagina(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    donato = await donatore_letto(fabbrica, altro)

    job_id, esito = await _conferma(fabbrica, io)

    assert isinstance(esito, Confermato)
    assert esito.pagine_da_eliminare == tuple(f"{io}/{job_id}/pagina-{n:03d}" for n in range(1, 4))
    assert await _job(fabbrica, io, TIPO_PAGINA) == []
    [matching] = await _job(fabbrica, io, TIPO_MATCHING_VOLANTINO)
    assert matching["stato"] == "pending"
    assert matching["payload"] == {"flyer_id": str(esito.flyer_id)}
    copiate, originali = await _offerte(fabbrica, io), await _offerte(fabbrica, altro)
    assert len(copiate) == len(originali) == 3
    for nuova, vecchia in zip(copiate, originali, strict=True):
        assert nuova["id"] != vecchia["id"]
        assert (nuova["user_id"], nuova["flyer_id"], nuova["fonte_id"]) == (
            io,
            esito.flyer_id,
            esito.flyer_id,
        )
        assert (nuova["fonte"], nuova["stato"]) == ("volantino", "auto")
        for colonna in ("group_id", "product_id", "gruppo_rifiutato_id", "confidenza"):
            assert nuova[colonna] is None
        assert {c: nuova[c] for c in COLONNE_OFFERTA_COPIATE} == {
            c: vecchia[c] for c in COLONNE_OFFERTA_COPIATE
        }
    async with fabbrica() as session:
        embedding = await session.scalar(
            text("SELECT count(*) FROM offer WHERE user_id = :u AND embedding IS NOT NULL"),
            {"u": io},
        )
    assert embedding == 0
    [preparazione] = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :i", i=job_id)
    assert preparazione["risultato"]["esito"] == "confermata"
    assert preparazione["risultato"][CHIAVE_OFFERTE_RIUSATE] == 3
    # Il volantino nuovo è dell'utente, con la sua testata: nulla della testata altrui.
    [flyer] = await _righe(fabbrica, "SELECT * FROM flyer WHERE id = :i", i=esito.flyer_id)
    assert (flyer["user_id"], flyer["numero_pagine"], flyer["sha256"]) == (io, 3, IMPRONTA)
    assert donato != esito.flyer_id
    # La pagina del volantino lo dice (ticket 04); il volantino del donatore no.
    [letto] = await volantini_dell_utente(fabbrica, user_id=io)
    assert (letto.riusate, letto.offerte, letto.pagine.totale) == (3, 3, 0)
    [suo] = await volantini_dell_utente(fabbrica, user_id=altro)
    assert suo.riusate is None


# 2 -------------------------------------------------------------------------------------------


async def test_le_righe_del_donatore_restano_identiche(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    await donatore_letto(fabbrica, altro)
    latte = await gruppo(fabbrica, altro)
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Offer)
            .where(Offer.user_id == altro)
            .values(
                group_id=latte,
                confidenza=Decimal("0.9"),
                embedding=list(vettore_finto("latte")),
            )
        )
    prima = await _offerte(fabbrica, altro)

    await _conferma(fabbrica, io)

    assert await _offerte(fabbrica, altro) == prima
    assert all(r["group_id"] is None for r in await _offerte(fabbrica, io))


# 3 -------------------------------------------------------------------------------------------


async def test_l_offerta_staccata_del_donatore_si_copia_pulita(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    await donatore_letto(fabbrica, altro)
    latte = await gruppo(fabbrica, altro)
    [prima, *_] = await _offerte(fabbrica, altro)
    await _righe_scrivi(
        fabbrica, "UPDATE offer SET group_id = :g WHERE id = :i", g=latte, i=prima["id"]
    )
    assert await stacca_offerta(fabbrica, user_id=altro, offer_id=prima["id"]) is not None

    await _conferma(fabbrica, io)

    copiate = await _offerte(fabbrica, io)
    assert len(copiate) == 3
    assert {(r["stato"], r["gruppo_rifiutato_id"]) for r in copiate} == {("auto", None)}


# 4 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stato", ["pending", "running", "failed"])
async def test_donatore_con_una_pagina_non_finita_non_si_riusa(
    fabbrica: Fabbrica, stato: str
) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    donato = await donatore_letto(fabbrica, altro)
    await _righe_scrivi(
        fabbrica,
        "UPDATE job SET stato = :s WHERE tipo = :t AND payload->>'flyer_id' = :f "
        "AND payload->>'pagina' = '2'",
        s=stato,
        t=TIPO_PAGINA,
        f=str(donato),
    )

    _, esito = await _conferma(fabbrica, io)

    await _strada_normale(fabbrica, io, esito)


# 5 -------------------------------------------------------------------------------------------


async def test_donatore_non_incluso_non_si_riusa(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    donato = await donatore_letto(fabbrica, altro)
    await _righe_scrivi(fabbrica, "UPDATE flyer SET incluso = false WHERE id = :i", i=donato)

    _, esito = await _conferma(fabbrica, io)

    await _strada_normale(fabbrica, io, esito)


async def test_donatore_senza_offerte_non_si_riusa(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    await volantino_confermato(fabbrica, altro, pagine=2, impronta=IMPRONTA)
    await _chiudi_pagine(fabbrica)

    _, esito = await _conferma(fabbrica, io)

    await _strada_normale(fabbrica, io, esito)


# 6 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cambio",
    [
        {"catena": Catena.EUROSPIN},
        {"validita_da": date(2026, 12, 2)},
        {"validita_a": date(2026, 12, 8)},
    ],
)
async def test_testata_con_catena_o_date_diverse_non_riusa(
    fabbrica: Fabbrica, cambio: dict[str, Any]
) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    await donatore_letto(fabbrica, altro)

    _, esito = await _conferma(fabbrica, io, testata=replace(TESTATA, **cambio))

    await _strada_normale(fabbrica, io, esito)


# 7 -------------------------------------------------------------------------------------------


async def test_testata_non_inclusa_non_copia_e_non_accoda_matching(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    await donatore_letto(fabbrica, altro)

    job_id, esito = await _conferma(fabbrica, io, testata=replace(TESTATA, incluso=False))

    assert isinstance(esito, Confermato) and len(esito.pagine_da_eliminare) == 3
    assert await _offerte(fabbrica, io) == []
    assert await _job(fabbrica, io, TIPO_PAGINA) == []
    assert await _job(fabbrica, io, TIPO_MATCHING_VOLANTINO) == []
    [preparazione] = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :i", i=job_id)
    assert CHIAVE_OFFERTE_RIUSATE not in preparazione["risultato"]


# 8 -------------------------------------------------------------------------------------------


async def test_un_volantino_copiato_e_a_sua_volta_un_donatore(fabbrica: Fabbrica) -> None:
    primo, secondo, io = await utente(fabbrica), await utente(fabbrica), await utente(fabbrica)
    # Il primo donatore sparisce dopo la copia: resta solo il volantino copiato (zero `Job`).
    await donatore_letto(fabbrica, primo)
    await _conferma(fabbrica, secondo)
    await _righe_scrivi(fabbrica, "DELETE FROM flyer WHERE user_id = :u", u=primo)
    assert len(await _offerte(fabbrica, secondo)) == 3

    _, esito = await _conferma(fabbrica, io)

    assert isinstance(esito, Confermato) and len(esito.pagine_da_eliminare) == 3
    assert len(await _offerte(fabbrica, io)) == 3
    assert await _job(fabbrica, io, TIPO_PAGINA) == []


async def test_donatore_inserito_direttamente_senza_job_si_riusa(fabbrica: Fabbrica) -> None:
    """Come i volantini del seed: nessun `Job`; qui con l'impronta del file."""
    altro, io = await utente(fabbrica), await utente(fabbrica)
    async with fabbrica() as session, session.begin():
        flyer_id = await session.scalar(
            insert(Flyer)
            .values(
                user_id=altro,
                catena="lidl",
                validita_da=TESTATA.validita_da,
                validita_a=TESTATA.validita_a,
                tipo="settimanale",
                sha256=IMPRONTA,
                incluso=True,
            )
            .returning(Flyer.id)
        )
    await offerta_diretta(
        fabbrica, altro, flyer_id, "Pane", da=TESTATA.validita_da, a=TESTATA.validita_a
    )

    _, esito = await _conferma(fabbrica, io)

    assert [r["testo_grezzo"] for r in await _offerte(fabbrica, io)] == ["Pane"]
    assert isinstance(esito, Confermato) and esito.pagine_da_eliminare


# 9 -------------------------------------------------------------------------------------------


async def test_stesso_utente_stessa_impronta_e_gia_salvato(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await donatore_letto(fabbrica, io)

    _, esito = await _conferma(fabbrica, io)

    assert isinstance(esito, GiaSalvato)
    assert len(await _righe(fabbrica, "SELECT id FROM flyer")) == 1


# 10 ------------------------------------------------------------------------------------------


async def test_riuso_previsto_negli_stessi_casi(fabbrica: Fabbrica) -> None:
    altro, io = await utente(fabbrica), await utente(fabbrica)
    job_id = await preparazione_da_confermare(fabbrica, io, impronta=IMPRONTA, pagine=3)
    previsto = {"user_id": io, "job_id": job_id}

    assert not await riuso_previsto(fabbrica, **previsto, testata=TESTATA)
    donato = await donatore_letto(fabbrica, altro)
    assert await riuso_previsto(fabbrica, **previsto, testata=TESTATA)
    assert not await riuso_previsto(fabbrica, **previsto, testata=replace(TESTATA, incluso=False))
    assert not await riuso_previsto(
        fabbrica, **previsto, testata=replace(TESTATA, validita_a=date(2026, 12, 9))
    )
    # La preparazione di un altro utente: falso.
    terzo = await utente(fabbrica)
    assert not await riuso_previsto(fabbrica, user_id=terzo, job_id=job_id, testata=TESTATA)
    # Una pagina del donatore riaperta: falso.
    await _righe_scrivi(
        fabbrica,
        "UPDATE job SET stato = 'failed' WHERE tipo = :t AND payload->>'flyer_id' = :f "
        "AND payload->>'pagina' = '1'",
        t=TIPO_PAGINA,
        f=str(donato),
    )
    assert not await riuso_previsto(fabbrica, **previsto, testata=TESTATA)


# 11 ------------------------------------------------------------------------------------------


def test_ogni_colonna_di_offer_e_copiata_o_esclusa() -> None:
    copiate, escluse = set(COLONNE_OFFERTA_COPIATE), set(COLONNE_OFFERTA_ESCLUSE)
    assert len(copiate) == len(COLONNE_OFFERTA_COPIATE) == 15
    assert not copiate & escluse
    assert copiate | escluse == {c.name for c in Offer.__table__.columns}
