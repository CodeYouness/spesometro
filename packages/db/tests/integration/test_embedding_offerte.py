"""Embedding delle offerte (ticket 03 della chat): lettura, scrittura, accodamento dei `Job`."""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from spesometro_core.provider.finto import IncorporatoreFinto, vettore_finto
from spesometro_db import create_engine, create_session_factory
from spesometro_db.embedding import (
    TIPO_EMBEDDING_OFFERTE,
    accoda_embedding,
    accoda_embedding_mancanti,
    incorpora_offerte,
    offerte_senza_embedding,
)
from spesometro_db.models import Job, Offer
from spesometro_db.pulizie import azzera_embedding_scaduti
from sqlalchemy import func, select, update

from packages.db.tests.integration.dati_magazzino import Fabbrica, gruppo, utente
from packages.db.tests.integration.dati_volantini import offerta, volantino

DA, A = date(2026, 12, 7), date(2026, 12, 13)
OGGI = date(2026, 12, 9)
DOPO = date(2026, 12, 14)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _embedding(fabbrica: Fabbrica, offer_id: uuid.UUID) -> list[float] | None:
    async with fabbrica() as session:
        valore = await session.scalar(select(Offer.embedding).where(Offer.id == offer_id))
    return None if valore is None else [float(v) for v in valore]


async def test_incorpora_le_offerte_del_volantino_col_testo_e_il_gruppo(
    fabbrica: Fabbrica,
) -> None:
    uid = await utente(fabbrica)
    tonno = await gruppo(fabbrica, uid, nome="tonno in scatola", unita_base="kg")
    flyer = await volantino(fabbrica, uid, da=DA, a=A)
    abbinata = await offerta(
        fabbrica, uid, flyer, "Tonno all'olio 3x80 g", da=DA, a=A, marca="Mare", group_id=tonno
    )
    libera = await offerta(fabbrica, uid, flyer, "Biscotti frollini", da=DA, a=A)
    finto = IncorporatoreFinto()

    esito = await incorpora_offerte(fabbrica, finto, user_id=uid, oggi=OGGI, flyer_id=flyer)

    assert esito.offerte == 2
    assert esito.costo_usd > 0
    assert sorted(finto.chiamate[0]) == [
        "Biscotti frollini",
        "Mare | Tonno all'olio 3x80 g | tonno in scatola",
    ]
    vettore = await _embedding(fabbrica, abbinata)
    assert vettore == pytest.approx(
        list(vettore_finto("Mare | Tonno all'olio 3x80 g | tonno in scatola"))
    )
    assert await _embedding(fabbrica, libera) is not None


async def test_nessuna_chiamata_se_tutte_hanno_gia_l_embedding(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    flyer = await volantino(fabbrica, uid, da=DA, a=A)
    await offerta(fabbrica, uid, flyer, "Latte", da=DA, a=A)
    finto = IncorporatoreFinto()
    await incorpora_offerte(fabbrica, finto, user_id=uid, oggi=OGGI, flyer_id=flyer)

    esito = await incorpora_offerte(fabbrica, finto, user_id=uid, oggi=OGGI, flyer_id=flyer)

    assert esito.offerte == 0
    assert len(finto.chiamate) == 1


async def test_solo_le_offerte_valide_e_dell_utente(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    flyer = await volantino(fabbrica, uid, da=DA, a=A)
    valida = await offerta(fabbrica, uid, flyer, "Valida", da=DA, a=A)
    await offerta(fabbrica, uid, flyer, "Scaduta", da=date(2026, 11, 1), a=date(2026, 11, 7))
    flyer_altro = await volantino(fabbrica, altro, da=DA, a=A)
    await offerta(fabbrica, altro, flyer_altro, "Di un altro", da=DA, a=A)

    async with fabbrica() as session:
        trovate = await offerte_senza_embedding(session, user_id=uid, oggi=OGGI)

    assert [o.id for o in trovate] == [valida]


async def test_un_volantino_scaduto_non_riceve_embedding(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    flyer = await volantino(fabbrica, uid, da=DA, a=A)
    scaduta = await offerta(fabbrica, uid, flyer, "Latte", da=DA, a=A)
    finto = IncorporatoreFinto()

    ultimo = await incorpora_offerte(fabbrica, finto, user_id=uid, oggi=A, flyer_id=flyer)
    assert ultimo.offerte == 1  # l'ultimo giorno vale ancora
    assert await azzera_embedding_scaduti(fabbrica, oggi=DOPO) == 1
    dopo = await incorpora_offerte(fabbrica, finto, user_id=uid, oggi=DOPO, flyer_id=flyer)

    assert (dopo.offerte, len(finto.chiamate)) == (0, 1)
    assert await _embedding(fabbrica, scaduta) is None


async def test_si_azzerano_solo_le_scadute_di_tutti_gli_utenti(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    scadute, vive = [], []
    for u in (uid, altro):
        flyer = await volantino(fabbrica, u, da=DA, a=A)
        for testo, fine, dove in (("Scaduta", A, scadute), ("Viva", DOPO, vive)):
            dove.append(await offerta(fabbrica, u, flyer, testo, da=DA, a=fine))
        await incorpora_offerte(fabbrica, IncorporatoreFinto(), user_id=u, oggi=A, flyer_id=flyer)
    async with fabbrica() as session, session.begin():
        await session.execute(update(Offer).where(Offer.id == vive[0]).values(validita_a=None))

    assert await azzera_embedding_scaduti(fabbrica, oggi=A) == 0
    assert await azzera_embedding_scaduti(fabbrica, oggi=DOPO) == 2
    assert await azzera_embedding_scaduti(fabbrica, oggi=DOPO) == 0

    assert [await _embedding(fabbrica, o) for o in scadute] == [None, None]
    assert all([await _embedding(fabbrica, o) is not None for o in vive])
    async with fabbrica() as session:  # le offerte restano tutte
        assert await session.scalar(select(func.count()).select_from(Offer)) == 4


async def test_un_arretrato_si_smaltisce_a_blocchi(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    flyer = await volantino(fabbrica, uid, da=DA, a=A)
    for n in range(5):
        await offerta(fabbrica, uid, flyer, f"Offerta {n}", da=DA, a=A)
    await incorpora_offerte(fabbrica, IncorporatoreFinto(), user_id=uid, oggi=A, flyer_id=flyer)

    passate = [
        await azzera_embedding_scaduti(fabbrica, oggi=DOPO, righe=2, blocchi=2) for _ in range(3)
    ]

    assert passate == [4, 1, 0]


async def test_errore_del_servizio_sale_e_non_scrive(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    flyer = await volantino(fabbrica, uid, da=DA, a=A)
    offer_id = await offerta(fabbrica, uid, flyer, "Latte", da=DA, a=A)

    with pytest.raises(TimeoutError):
        await incorpora_offerte(
            fabbrica,
            IncorporatoreFinto(errore=TimeoutError()),
            user_id=uid,
            oggi=OGGI,
            flyer_id=flyer,
        )

    assert await _embedding(fabbrica, offer_id) is None


async def _job_di_embedding(fabbrica: Fabbrica) -> list[uuid.UUID]:
    async with fabbrica() as session:
        return list(
            await session.scalars(select(Job.user_id).where(Job.tipo == TIPO_EMBEDDING_OFFERTE))
        )


async def test_notturno_accoda_solo_chi_ha_offerte_valide_senza_embedding(
    fabbrica: Fabbrica,
) -> None:
    serve, gia_fatte, scadute, nessuna = [await utente(fabbrica) for _ in range(4)]
    for uid in (serve, gia_fatte):
        flyer = await volantino(fabbrica, uid, da=DA, a=A)
        await offerta(fabbrica, uid, flyer, "Latte", da=DA, a=A)
    await incorpora_offerte(fabbrica, IncorporatoreFinto(), user_id=gia_fatte, oggi=OGGI)
    flyer = await volantino(fabbrica, scadute, da=date(2026, 11, 1), a=date(2026, 11, 7))
    await offerta(fabbrica, scadute, flyer, "Latte", da=date(2026, 11, 1), a=date(2026, 11, 7))
    del nessuna

    async with fabbrica() as session, session.begin():
        accodati = await accoda_embedding_mancanti(session, giorno=OGGI)
    async with fabbrica() as session, session.begin():
        di_nuovo = await accoda_embedding_mancanti(session, giorno=OGGI)

    assert accodati == 1
    assert di_nuovo == 0  # il primo è ancora aperto
    assert await _job_di_embedding(fabbrica) == [serve]


async def test_accoda_embedding_ritrova_quello_aperto(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    async with fabbrica() as session, session.begin():
        primo = await accoda_embedding(session, user_id=uid)
    async with fabbrica() as session, session.begin():
        secondo = await accoda_embedding(session, user_id=uid)
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == primo).values(stato="done"))
    async with fabbrica() as session, session.begin():
        terzo = await accoda_embedding(session, user_id=uid)

    assert primo == secondo != terzo
