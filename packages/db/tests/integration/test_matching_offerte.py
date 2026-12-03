"""Abbinamento delle `Offer` ai gruppi (ticket 08): alias, trigrammi, zona grigia, unità."""

import uuid
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.matching_offerte import PassoOfferta
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching_offerte import abbina_offerte
from spesometro_db.models import Flyer, Offer, Product, ProductAlias, ProductGroup
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

Fabbrica = async_sessionmaker[AsyncSession]
DA, A = date(2026, 12, 1), date(2026, 12, 7)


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


async def _gruppo(
    fabbrica: Fabbrica, user_id: uuid.UUID, nome: str, unita_base: str = "L"
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome=nome,
                categoria="altro",
                unita_base=unita_base,
                tipo_durata="durata_stimata",
            )
            .returning(ProductGroup.id)
        )


async def _prodotto_con_alias(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    normalizzato: str,
    *,
    catena: str = "lidl",
    stato: str = "auto",
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        product_id = await session.scalar(
            insert(Product)
            .values(
                user_id=user_id,
                nome="Prodotto",
                group_id=group_id,
                unita_di_vendita="pezzo",
                unita_base="L",
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
            .returning(Product.id)
        )
        await session.execute(
            insert(ProductAlias).values(
                user_id=user_id,
                catena=catena,
                testo_grezzo=normalizzato.upper(),
                testo_normalizzato=normalizzato,
                product_id=product_id,
                fonte=Fonte.SCONTRINO.value,
                stato=stato,
                confidenza=Decimal("0.9"),
            )
        )
    return product_id


async def _volantino(fabbrica: Fabbrica, user_id: uuid.UUID, catena: str = "lidl") -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(Flyer)
            .values(
                user_id=user_id,
                catena=catena,
                validita_da=DA,
                validita_a=A,
                tipo="settimanale",
                sha256=uuid.uuid4().hex,
                numero_pagine=1,
            )
            .returning(Flyer.id)
        )


async def _offerta(
    fabbrica: Fabbrica, user_id: uuid.UUID, flyer_id: uuid.UUID, testo: str, **campi: Any
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "flyer_id": flyer_id,
        "pagina": 1,
        "testo_grezzo": testo,
        "prezzo_confezione": Decimal("1.29"),
        "validita_da": DA,
        "validita_a": A,
        "fonte": "volantino",
        "fonte_id": flyer_id,
    } | campi
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Offer).values(**valori).returning(Offer.id))


async def _offerta_letta(fabbrica: Fabbrica, offer_id: uuid.UUID) -> RowMapping:
    [riga] = await _righe(fabbrica, "SELECT * FROM offer WHERE id = :id", id=offer_id)
    return riga


async def _catalogo(fabbrica: Fabbrica) -> tuple[int, int, int]:
    [r] = await _righe(
        fabbrica,
        "SELECT (SELECT count(*) FROM product) p, (SELECT count(*) FROM product_group) g, "
        "(SELECT count(*) FROM product_alias) a",
    )
    return r["p"], r["g"], r["a"]


async def test_alias_esatto_porta_gruppo_e_prodotto_senza_modello(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    gruppo = await _gruppo(fabbrica, utente, "Latte parzialmente scremato")
    prodotto = await _prodotto_con_alias(fabbrica, utente, gruppo, "milbona latte p s 1l")
    flyer = await _volantino(fabbrica, utente)
    offerta = await _offerta(fabbrica, utente, flyer, "Latte P.S. 1 L", marca="Milbona")
    provider = ProviderFinto([])

    esito = await abbina_offerte(fabbrica, provider, user_id=utente, flyer_id=flyer)

    riga = await _offerta_letta(fabbrica, offerta)
    assert (riga["group_id"], riga["product_id"], riga["confidenza"]) == (
        gruppo,
        prodotto,
        Decimal("1.000"),
    )
    assert riga["stato"] == "auto"
    assert esito.per_passo == {PassoOfferta.ALIAS: 1}
    assert provider.chiamate == []


async def test_somiglianza_alta_porta_il_gruppo_senza_prodotto(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    gruppo = await _gruppo(fabbrica, utente, "Latte parzialmente scremato")
    flyer = await _volantino(fabbrica, utente)
    offerta = await _offerta(fabbrica, utente, flyer, "Latte parzialmente scremato")
    prima = await _catalogo(fabbrica)

    esito = await abbina_offerte(fabbrica, ProviderFinto([]), user_id=utente, flyer_id=flyer)

    riga = await _offerta_letta(fabbrica, offerta)
    assert (riga["group_id"], riga["product_id"]) == (gruppo, None)
    assert riga["confidenza"] >= Decimal("0.85")
    assert esito.per_passo == {PassoOfferta.TRIGRAMMI: 1}
    assert await _catalogo(fabbrica) == prima  # nessun prodotto, gruppo o alias nuovo


async def test_zona_grigia_decide_il_modello_tra_i_gruppi_candidati(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    gruppo = await _gruppo(fabbrica, utente, "Latte parzialmente scremato")
    flyer = await _volantino(fabbrica, utente)
    scelta = await _offerta(fabbrica, utente, flyer, "Latte parz. scremato")  # 0,68
    nessuno = await _offerta(fabbrica, utente, flyer, "Latte di soia", marca="Vemondo")
    provider = ProviderFinto(
        [
            risposta_finta(
                {
                    "offerte": [
                        {"offerta": 1, "gruppo_id": "g1", "confidenza": 0.7},
                        {"offerta": 2, "gruppo_id": None, "confidenza": 0.9},
                    ]
                }
            )
        ]
    )
    prima = await _catalogo(fabbrica)

    esito = await abbina_offerte(fabbrica, provider, user_id=utente, flyer_id=flyer)

    assert len(provider.chiamate) == 1
    riga = await _offerta_letta(fabbrica, scelta)
    assert (riga["group_id"], riga["product_id"], riga["confidenza"]) == (
        gruppo,
        None,
        Decimal("0.700"),
    )
    assert (await _offerta_letta(fabbrica, nessuno))["group_id"] is None
    assert esito.per_passo == {PassoOfferta.MODELLO: 1}
    assert (esito.non_mappate, esito.modello) == (1, "claude-haiku-5-5")
    assert esito.costo_usd > 0
    assert await _catalogo(fabbrica) == prima


async def test_sotto_la_soglia_bassa_non_mappata_senza_modello(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _gruppo(fabbrica, utente, "Latte parzialmente scremato")
    flyer = await _volantino(fabbrica, utente)
    offerta = await _offerta(fabbrica, utente, flyer, "Detersivo lavatrice")
    provider = ProviderFinto([])

    esito = await abbina_offerte(fabbrica, provider, user_id=utente, flyer_id=flyer)

    assert (await _offerta_letta(fabbrica, offerta))["group_id"] is None
    assert (esito.offerte, esito.non_mappate, esito.abbinate) == (1, 1, 0)
    assert provider.chiamate == []


async def test_unita_diversa_dal_gruppo_si_abbina_e_si_conta(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # I gruppi nati dagli scontrini sono al pezzo; le offerte dei volantini in kg o L.
    gruppo = await _gruppo(fabbrica, utente, "Latte parzialmente scremato", unita_base="pezzo")
    flyer = await _volantino(fabbrica, utente)
    al_litro = await _offerta(
        fabbrica, utente, flyer, "Latte parzialmente scremato", unita="L", prezzo_unitario=1
    )
    al_pezzo = await _offerta(
        fabbrica, utente, flyer, "Latte parzialmente scremato", confezione_unita="pezzo"
    )

    esito = await abbina_offerte(fabbrica, ProviderFinto([]), user_id=utente, flyer_id=flyer)

    assert (await _offerta_letta(fabbrica, al_litro))["group_id"] == gruppo
    assert (await _offerta_letta(fabbrica, al_pezzo))["group_id"] == gruppo
    assert (esito.abbinate, esito.non_mappate, esito.unita_incompatibili) == (2, 0, 1)


async def test_il_gruppo_rifiutato_non_si_ripropone_ma_un_altro_si(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    rifiutato = await _gruppo(fabbrica, utente, "Latte parzialmente scremato")
    flyer = await _volantino(fabbrica, utente)
    offerta = await _offerta(
        fabbrica,
        utente,
        flyer,
        "Latte parzialmente scremato",
        gruppo_rifiutato_id=rifiutato,
        stato="rifiutato",
    )
    provider = ProviderFinto([])

    await abbina_offerte(fabbrica, provider, user_id=utente, flyer_id=flyer)
    assert (await _offerta_letta(fabbrica, offerta))["group_id"] is None

    altro = await _gruppo(fabbrica, utente, "Latte parzialmente scremato UHT")
    await abbina_offerte(fabbrica, provider, user_id=utente, flyer_id=flyer)
    riga = await _offerta_letta(fabbrica, offerta)
    assert (riga["group_id"], riga["stato"], riga["gruppo_rifiutato_id"]) == (
        altro,
        "auto",
        rifiutato,
    )
    assert provider.chiamate == []


async def test_offerte_valide_solo_quelle_non_scadute_e_solo_i_gruppi_dell_utente(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    altro_utente = uuid.uuid4()
    await crea_profilo(fabbrica, altro_utente)
    await _gruppo(fabbrica, altro_utente, "Latte parzialmente scremato")
    flyer = await _volantino(fabbrica, utente)
    valida = await _offerta(fabbrica, utente, flyer, "Latte parzialmente scremato")
    scaduta = await _offerta(
        fabbrica, utente, flyer, "Latte parzialmente scremato", validita_a=date(2026, 12, 2)
    )

    # Senza gruppi dell'utente nulla si abbina, nemmeno al gruppo dell'altro.
    esito = await abbina_offerte(
        fabbrica, ProviderFinto([]), user_id=utente, valide_il=date(2026, 12, 3)
    )
    assert (esito.offerte, esito.abbinate) == (1, 0)

    gruppo = await _gruppo(fabbrica, utente, "Latte parzialmente scremato")
    esito = await abbina_offerte(
        fabbrica, ProviderFinto([]), user_id=utente, valide_il=date(2026, 12, 3)
    )
    assert esito.abbinate == 1
    assert (await _offerta_letta(fabbrica, valida))["group_id"] == gruppo
    assert (await _offerta_letta(fabbrica, scaduta))["group_id"] is None
