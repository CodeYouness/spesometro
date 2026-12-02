"""Coda di revisione: elenco di ciò che è `auto`, conteggio e conferma (ticket 13).

Postgres usa e getta; il catalogo si prepara inserendo direttamente prodotti, gruppi e alias
come li scrive il matching (`stato` `auto`). Dati sintetici.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    ProdottoInRevisione,
    conferma_abbinamento,
    conferma_prodotto,
    conta_elementi_in_revisione,
    elementi_in_revisione,
    prodotti_da_verificare,
)
from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]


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


async def _gruppo(fabbrica: Fabbrica, user_id: uuid.UUID, *, unita_base: str = "L") -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome="latte",
                categoria="latte e panna",
                unita_base=unita_base,
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
            .returning(ProductGroup.id)
        )


async def _prodotto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    nome: str = "Latte UHT",
    stato: str = "auto",
    confidenza: str | None = "0.900",
    dimensione_stimata: bool = False,
    **altri: Any,
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "nome": nome,
        "group_id": group_id,
        "unita_di_vendita": "pezzo",
        "dimensione_originale_quantita": Decimal("1"),
        "dimensione_originale_unita": "L",
        "dimensione_base": Decimal("1"),
        "unita_base": "L",
        "fonte": "scontrino",
        "stato": stato,
        "confidenza": None if confidenza is None else Decimal(confidenza),
        "dimensione_stimata": dimensione_stimata,
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def _alias(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    *,
    testo: str = "LATTE UHT 1L",
    stato: str = "auto",
    confidenza: str | None = "0.900",
    catena: str = "lidl",
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductAlias)
            .values(
                user_id=user_id,
                testo_grezzo=testo,
                testo_normalizzato=testo.lower(),
                catena=catena,
                product_id=product_id,
                fonte="scontrino",
                stato=stato,
                confidenza=None if confidenza is None else Decimal(confidenza),
            )
            .returning(ProductAlias.id)
        )


async def _elenco(fabbrica: Fabbrica, user_id: uuid.UUID) -> list[Any]:
    async with fabbrica() as session:
        return list(await elementi_in_revisione(session, user_id=user_id))


async def test_l_elenco_ha_alias_e_prodotti_auto_dell_utente_a_confidenza_crescente(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo, nome="Latte UHT", confidenza="0.700")
    panna = await _prodotto(fabbrica, io, gruppo, nome="Panna", confidenza="0.950")
    alias_latte = await _alias(fabbrica, io, latte, testo="LATTE UHT 1L", confidenza="0.800")
    alias_panna = await _alias(fabbrica, io, panna, testo="PANNA 200ML", confidenza="0.400")
    # Fuori dall'elenco: rivisti, rifiutati, dell'altro utente.
    rivisto = await _prodotto(fabbrica, io, gruppo, nome="Rivisto", stato="rivisto")
    await _alias(fabbrica, io, rivisto, testo="RIVISTO", stato="rivisto")
    await _alias(fabbrica, io, latte, testo="PANNA 200ML", stato="rifiutato", confidenza="0.1")
    await _prodotto(fabbrica, io, gruppo, nome="Rifiutato", stato="rifiutato")
    gruppo_altro = await _gruppo(fabbrica, altro)
    suo = await _prodotto(fabbrica, altro, gruppo_altro, nome="Suo", confidenza="0.010")
    await _alias(fabbrica, altro, suo, testo="SUO", confidenza="0.010")

    elenco = await _elenco(fabbrica, io)

    assert [(type(e), e.id) for e in elenco] == [
        (AbbinamentoInRevisione, alias_panna),
        (ProdottoInRevisione, latte),
        (AbbinamentoInRevisione, alias_latte),
        (ProdottoInRevisione, panna),
    ]
    assert [e.confidenza for e in elenco] == [
        Decimal("0.400"),
        Decimal("0.700"),
        Decimal("0.800"),
        Decimal("0.950"),
    ]
    abbinamento = elenco[0]
    assert (abbinamento.testo_grezzo, abbinamento.catena, abbinamento.product_id) == (
        "PANNA 200ML",
        "lidl",
        panna,
    )
    assert abbinamento.nome_prodotto == "Panna"
    assert elenco[1].nome == "Latte UHT"
    assert elenco[1].nome_gruppo == "latte"


async def _riga(fabbrica: Fabbrica, user_id: uuid.UUID, product_id: uuid.UUID) -> None:
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 9, 12),
                totale=Decimal("5.34"),
            )
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo="LATTE UHT",
                quantita=Decimal("1"),
                prezzo=Decimal("5.34"),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )


async def _stato_alias(fabbrica: Fabbrica, alias_id: uuid.UUID) -> tuple[str, Decimal | None]:
    async with fabbrica() as session:
        riga = (
            await session.execute(
                select(ProductAlias.stato, ProductAlias.confidenza).where(
                    ProductAlias.id == alias_id
                )
            )
        ).one()
    return riga.stato, riga.confidenza


async def test_la_conferma_di_un_abbinamento_porta_l_alias_a_rivisto(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    latte = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    alias = await _alias(fabbrica, io, latte, confidenza="0.600")

    async with fabbrica() as session, session.begin():
        assert await conferma_abbinamento(session, user_id=io, alias_id=alias) is True

    # Solo lo stato: la confidenza resta quella del matching (il passo alias dà 1 ai rivisti).
    assert await _stato_alias(fabbrica, alias) == ("rivisto", Decimal("0.600"))
    assert alias not in [e.id for e in await _elenco(fabbrica, io)]


async def _prodotto_letto(fabbrica: Fabbrica, product_id: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(
                select(
                    Product.stato,
                    Product.dimensione_stimata,
                    Product.attributi_verificati,
                    Product.attributi,
                ).where(Product.id == product_id)
            )
        ).one()


async def _prezzi_da_scontrino(fabbrica: Fabbrica, product_id: uuid.UUID) -> list[Decimal]:
    async with fabbrica() as session:
        return list(
            await session.scalars(
                text(
                    "SELECT prezzo_unitario FROM price_observation"
                    " WHERE product_id = :p AND fonte = 'scontrino'"
                ),
                {"p": product_id},
            )
        )


async def test_la_conferma_di_un_prodotto_stimato_rende_affidabile_il_formato_non_gli_attributi(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    latte = await _prodotto(
        fabbrica,
        io,
        await _gruppo(fabbrica, io),
        dimensione_stimata=True,
        attributi=["lattosio"],
    )
    await _riga(fabbrica, io, latte)
    assert await _prezzi_da_scontrino(fabbrica, latte) == []

    async with fabbrica() as session, session.begin():
        assert await conferma_prodotto(session, user_id=io, product_id=latte) is True

    letto = await _prodotto_letto(fabbrica, latte)
    assert (letto.stato, letto.dimensione_stimata) == ("rivisto", False)
    # La conferma non vale per gli attributi (ADR 0021, punto 10): restano da verificare.
    assert (letto.attributi_verificati, letto.attributi) == (False, ["lattosio"])
    assert await _prezzi_da_scontrino(fabbrica, latte) == [Decimal("5.3400")]
    assert latte not in [e.id for e in await _elenco(fabbrica, io)]


async def _conta(fabbrica: Fabbrica, user_id: uuid.UUID) -> int:
    async with fabbrica() as session:
        return await conta_elementi_in_revisione(session, user_id=user_id)


async def test_il_conteggio_scende_di_uno_a_ogni_conferma(fabbrica: Fabbrica) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo)
    alias = await _alias(fabbrica, io, latte)
    rivisto = await _prodotto(fabbrica, io, gruppo, nome="Rivisto", stato="rivisto")
    await _alias(fabbrica, io, rivisto, testo="RIVISTO", stato="rivisto")
    await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro))
    assert await _conta(fabbrica, io) == 2

    async with fabbrica() as session, session.begin():
        await conferma_abbinamento(session, user_id=io, alias_id=alias)
    assert await _conta(fabbrica, io) == 1

    async with fabbrica() as session, session.begin():
        await conferma_prodotto(session, user_id=io, product_id=latte)
    assert await _conta(fabbrica, io) == 0
    assert await _conta(fabbrica, altro) == 1


async def test_la_conferma_su_un_elemento_di_un_altro_utente_non_scrive_nulla(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    suo = await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), dimensione_stimata=True)
    suo_alias = await _alias(fabbrica, altro, suo)

    async with fabbrica() as session, session.begin():
        assert await conferma_abbinamento(session, user_id=io, alias_id=suo_alias) is False
        assert await conferma_prodotto(session, user_id=io, product_id=suo) is False

    assert (await _stato_alias(fabbrica, suo_alias))[0] == "auto"
    letto = await _prodotto_letto(fabbrica, suo)
    assert (letto.stato, letto.dimensione_stimata) == ("auto", True)
    assert await _conta(fabbrica, altro) == 2


async def test_i_prodotti_confermati_con_attributi_non_verificati_restano_da_verificare(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo, nome="Latte", attributi=["lattosio"])
    await _prodotto(fabbrica, io, gruppo, nome="Auto")  # ancora in coda: non qui
    verificato = await _prodotto(
        fabbrica, io, gruppo, nome="Verificato", stato="rivisto", attributi_verificati=True
    )
    await _prodotto(fabbrica, io, gruppo, nome="Rifiutato", stato="rifiutato")
    await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), stato="rivisto")

    async with fabbrica() as session, session.begin():
        await conferma_prodotto(session, user_id=io, product_id=latte)
    async with fabbrica() as session:
        da_verificare = await prodotti_da_verificare(session, user_id=io)

    assert [(p.id, p.stato, p.attributi) for p in da_verificare] == [
        (latte, "rivisto", ("lattosio",))
    ]
    assert verificato not in [p.id for p in da_verificare]
    # Non sono elementi in revisione: il conteggio della home non li conta.
    assert await _conta(fabbrica, io) == 1
