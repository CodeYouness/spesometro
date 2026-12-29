"""Le offerte seguono il gruppo del prodotto spostato in revisione (S3-5 ticket 07, ADR 0029
punto 7)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.categorie import Categoria
from spesometro_core.enumerazioni import TipoDurata
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_core.matching_modello import GruppoNuovo
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.guardrail import ControlloSpesa
from spesometro_db.models import Flyer, Offer, Product, ProductAlias, ProductGroup
from spesometro_db.revisione import cambia_gruppo, sposta_in_gruppo_nuovo
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Le correzioni qui non arrivano ai tetti: quelli li prova `test_riprova_offerte`.
CONTROLLO = ControlloSpesa(LIMITI_DEFAULT, datetime(2026, 11, 25, 12, 0, tzinfo=UTC))

type Fabbrica = async_sessionmaker[AsyncSession]
VALIDA = (date(2026, 12, 1), date(2026, 12, 7))
SCADUTA = (date(2026, 11, 3), date(2026, 11, 9))
UNO = Decimal("1.000")


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def _gruppo(fabbrica: Fabbrica, user_id: uuid.UUID, nome: str) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome=nome,
                categoria="latte e panna",
                unita_base="L",
                tipo_durata="durata_stimata",
            )
            .returning(ProductGroup.id)
        )


async def _prodotto_auto(
    fabbrica: Fabbrica, user_id: uuid.UUID, group_id: uuid.UUID, nome: str
) -> uuid.UUID:
    """Un prodotto `auto` con un alias: un elemento in revisione."""
    async with fabbrica() as session, session.begin():
        prodotto = await session.scalar(
            insert(Product)
            .values(
                user_id=user_id,
                nome=nome,
                group_id=group_id,
                unita_di_vendita="pezzo",
                unita_base="L",
                dimensione_base=Decimal(1),
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
            .returning(Product.id)
        )
        await session.execute(
            insert(ProductAlias).values(
                user_id=user_id,
                catena="lidl",
                testo_grezzo=f"{nome.upper()} {prodotto}",
                testo_normalizzato=f"{nome.lower()} {prodotto}",
                product_id=prodotto,
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
        )
    return prodotto


async def _volantino(fabbrica: Fabbrica, user_id: uuid.UUID) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(Flyer)
            .values(
                user_id=user_id,
                catena="lidl",
                validita_da=VALIDA[0],
                validita_a=VALIDA[1],
                tipo="settimanale",
                sha256=uuid.uuid4().hex,
                numero_pagine=1,
            )
            .returning(Flyer.id)
        )


async def _offerta(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
    *,
    validita: tuple[date, date] = VALIDA,
    **campi: Any,
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "flyer_id": flyer_id,
        "pagina": 1,
        "testo_grezzo": f"OFFERTA {uuid.uuid4()}",
        "prezzo_confezione": Decimal("1.29"),
        "validita_da": validita[0],
        "validita_a": validita[1],
        "fonte": Fonte.VOLANTINO.value,
        "fonte_id": flyer_id,
        "confidenza": UNO,
    } | campi
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Offer).values(**valori).returning(Offer.id))


async def _offerte(fabbrica: Fabbrica, *ids: uuid.UUID) -> dict[uuid.UUID, RowMapping]:
    async with fabbrica() as session:
        righe = await session.execute(
            text(
                "SELECT id, group_id, product_id, gruppo_rifiutato_id, confidenza, stato "
                "FROM offer WHERE id = ANY(:ids)"
            ),
            {"ids": list(ids)},
        )
        return {r["id"]: r for r in righe.mappings()}


async def _altro_utente(fabbrica: Fabbrica) -> tuple[uuid.UUID, uuid.UUID]:
    """Un altro utente con un prodotto e un'offerta sua; restituisce l'offerta e il suo gruppo."""
    lui = await _utente(fabbrica)
    suo_gruppo = await _gruppo(fabbrica, lui, "Latte")
    suo = await _prodotto_auto(fabbrica, lui, suo_gruppo, "Latte PS")
    offerta = await _offerta(
        fabbrica, lui, await _volantino(fabbrica, lui), product_id=suo, group_id=suo_gruppo
    )
    return offerta, suo_gruppo


async def test_cambia_gruppo_porta_le_offerte_del_prodotto_nel_gruppo_nuovo(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    vecchio = await _gruppo(fabbrica, io, "Latte")
    nuovo = await _gruppo(fabbrica, io, "Latte UHT")
    altro_gruppo = await _gruppo(fabbrica, io, "Panna")
    latte = await _prodotto_auto(fabbrica, io, vecchio, "Latte PS")
    panna = await _prodotto_auto(fabbrica, io, vecchio, "Panna")
    flyer = await _volantino(fabbrica, io)

    valida = await _offerta(fabbrica, io, flyer, product_id=latte, group_id=vecchio)
    scaduta = await _offerta(
        fabbrica, io, flyer, validita=SCADUTA, product_id=latte, group_id=vecchio
    )
    # Rifiutata un altro gruppo, poi riabbinata per alias: si sposta.
    rifiuto_altro = await _offerta(
        fabbrica, io, flyer, product_id=latte, group_id=vecchio, gruppo_rifiutato_id=altro_gruppo
    )
    # Ha già detto «non è questo» al gruppo nuovo: resta senza gruppo.
    rifiuto_nuovo = await _offerta(
        fabbrica, io, flyer, product_id=latte, group_id=vecchio, gruppo_rifiutato_id=nuovo
    )
    # Senza gruppo (lo aveva rifiutato) ma col prodotto: lo segue nel gruppo nuovo.
    senza_gruppo = await _offerta(fabbrica, io, flyer, product_id=latte, confidenza=None)
    altro_prodotto = await _offerta(fabbrica, io, flyer, product_id=panna, group_id=vecchio)
    senza_prodotto = await _offerta(
        fabbrica, io, flyer, group_id=vecchio, confidenza=Decimal("0.8")
    )
    sua, suo_gruppo = await _altro_utente(fabbrica)

    async with fabbrica() as session, session.begin():
        assert await cambia_gruppo(
            session, user_id=io, product_id=latte, group_id=nuovo, controllo=CONTROLLO
        )

    offerte = await _offerte(
        fabbrica,
        valida,
        scaduta,
        rifiuto_altro,
        rifiuto_nuovo,
        senza_gruppo,
        altro_prodotto,
        senza_prodotto,
        sua,
    )
    for spostata in (valida, scaduta, rifiuto_altro, senza_gruppo):
        assert offerte[spostata]["group_id"] == nuovo
        assert offerte[spostata]["product_id"] == latte
        assert offerte[spostata]["stato"] == "auto"
    # Confidenza dell'abbinamento al prodotto: non cambia.
    assert offerte[valida]["confidenza"] == UNO
    assert offerte[rifiuto_altro]["gruppo_rifiutato_id"] == altro_gruppo

    rifiutata = offerte[rifiuto_nuovo]
    assert rifiutata["group_id"] is None
    assert rifiutata["confidenza"] is None
    assert rifiutata["gruppo_rifiutato_id"] == nuovo
    assert rifiutata["product_id"] == latte

    assert offerte[altro_prodotto]["group_id"] == vecchio
    assert offerte[senza_prodotto]["group_id"] == vecchio
    assert offerte[senza_prodotto]["confidenza"] == Decimal("0.800")
    assert offerte[sua]["group_id"] == suo_gruppo
    assert offerte[sua]["confidenza"] == UNO


async def test_cambia_gruppo_rifiutato_non_tocca_le_offerte(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    vecchio = await _gruppo(fabbrica, io, "Latte")
    latte = await _prodotto_auto(fabbrica, io, vecchio, "Latte PS")
    offerta = await _offerta(
        fabbrica, io, await _volantino(fabbrica, io), product_id=latte, group_id=vecchio
    )
    lui = await _utente(fabbrica)
    suo_gruppo = await _gruppo(fabbrica, lui, "Latte UHT")

    # Gruppo di un altro utente: nulla scritto, nemmeno sulle offerte.
    async with fabbrica() as session, session.begin():
        assert not await cambia_gruppo(
            session, user_id=io, product_id=latte, group_id=suo_gruppo, controllo=CONTROLLO
        )
    assert (await _offerte(fabbrica, offerta))[offerta]["group_id"] == vecchio


async def test_sposta_in_gruppo_nuovo_porta_le_offerte_del_prodotto(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    vecchio = await _gruppo(fabbrica, io, "Latte")
    latte = await _prodotto_auto(fabbrica, io, vecchio, "Latte PS")
    panna = await _prodotto_auto(fabbrica, io, vecchio, "Panna")
    flyer = await _volantino(fabbrica, io)
    valida = await _offerta(fabbrica, io, flyer, product_id=latte, group_id=vecchio)
    scaduta = await _offerta(
        fabbrica, io, flyer, validita=SCADUTA, product_id=latte, group_id=vecchio
    )
    altro_prodotto = await _offerta(fabbrica, io, flyer, product_id=panna, group_id=vecchio)
    sua, suo_gruppo = await _altro_utente(fabbrica)

    async with fabbrica() as session, session.begin():
        nuovo = await sposta_in_gruppo_nuovo(
            session,
            user_id=io,
            product_id=latte,
            gruppo=GruppoNuovo("Latte UHT", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 7),
            controllo=CONTROLLO,
        )
    assert nuovo is not None

    offerte = await _offerte(fabbrica, valida, scaduta, altro_prodotto, sua)
    assert offerte[valida]["group_id"] == nuovo
    assert offerte[scaduta]["group_id"] == nuovo
    assert offerte[valida]["confidenza"] == UNO
    assert offerte[altro_prodotto]["group_id"] == vecchio
    assert offerte[sua]["group_id"] == suo_gruppo
