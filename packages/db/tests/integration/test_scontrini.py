"""Scontrini salvati, riepilogo di uno, formati da confermare (S6-2). Postgres usa e getta."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.models import Product, ProductGroup, Receipt, ReceiptLine
from spesometro_db.revisione import (
    CampoNonValido,
    conferma_formato,
    correggi_formato,
    elementi_in_revisione,
    formati_da_confermare,
)
from spesometro_db.scontrini import riepilogo_scontrino, scontrini_salvati
from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from packages.db.tests.integration.dati_volantini import offerta, volantino

type Fabbrica = async_sessionmaker[AsyncSession]
OGGI = date(2026, 11, 25)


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


async def _gruppo(fabbrica: Fabbrica, user_id: uuid.UUID, unita_base: str = "kg") -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome="gruppo",
                categoria="altro",
                unita_base=unita_base,
                tipo_durata="non_deperibile",
            )
            .returning(ProductGroup.id)
        )


async def _prodotto(
    fabbrica: Fabbrica, user_id: uuid.UUID, group_id: uuid.UUID | None, **campi: Any
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "nome": "Pasta",
        "marca": "Barilla",
        "group_id": group_id,
        "unita_di_vendita": "pezzo",
        "dimensione_originale_quantita": Decimal("1"),
        "dimensione_originale_unita": "kg",
        "dimensione_base": Decimal("1"),
        "unita_base": "kg",
        "fonte": "scontrino",
        "stato": "auto",
        "dimensione_stimata": True,
    } | campi
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def _scontrino(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    quando: datetime,
    *righe: dict[str, Any],
    totale: str = "5.00",
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(user_id=user_id, data_ora=quando, catena="lidl", totale=Decimal(totale))
            .returning(Receipt.id)
        )
        for riga in righe:
            await session.execute(
                insert(ReceiptLine).values(
                    {
                        "user_id": user_id,
                        "receipt_id": receipt_id,
                        "testo_grezzo": "PASTA",
                        "quantita": Decimal(1),
                        "prezzo": Decimal("1.00"),
                        "fonte": "scontrino",
                        "fonte_id": receipt_id,
                    }
                    | riga
                )
            )
    return receipt_id


async def _osservati(fabbrica: Fabbrica, product_id: uuid.UUID) -> int:
    async with fabbrica() as session:
        return await session.scalar(
            text("SELECT count(*) FROM price_observation WHERE product_id = :p"), {"p": product_id}
        )


async def _letto(fabbrica: Fabbrica, product_id: uuid.UUID) -> Product:
    async with fabbrica() as session:
        return (await session.execute(select(Product).where(Product.id == product_id))).scalar_one()


async def test_gli_scontrini_salvati_a_pagine_dal_piu_recente_e_solo_i_propri(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    # Due con la stessa data e ora: l'ordine resta stabile e nessuno si perde tra due pagine.
    attesi = [
        await _scontrino(fabbrica, io, datetime(2026, 11, 1, 10), totale="1.00"),
        await _scontrino(fabbrica, io, datetime(2026, 11, 5, 10), totale="2.00"),
        await _scontrino(fabbrica, io, datetime(2026, 11, 5, 10), totale="3.00"),
        await _scontrino(fabbrica, io, datetime(2026, 11, 9, 10), totale="4.00"),
    ]
    await _scontrino(fabbrica, altro, datetime(2026, 11, 9, 10))

    async with fabbrica() as session:
        primi = await scontrini_salvati(session, user_id=io, limite=2)
        altri = await scontrini_salvati(session, user_id=io, limite=2, prima_di=primi[-1])
        fine = await scontrini_salvati(session, user_id=io, limite=2, prima_di=altri[-1])

    assert primi[0].id == attesi[3] and altri[-1].id == attesi[0]
    assert {s.id for s in [*primi, *altri]} == set(attesi)
    assert fine == []


async def test_il_riepilogo_conta_prodotti_e_gruppi_dello_scontrino(fabbrica: Fabbrica) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    pasta = await _prodotto(fabbrica, io, gruppo)
    altra_pasta = await _prodotto(fabbrica, io, gruppo, nome="Penne")
    senza_gruppo = await _prodotto(fabbrica, io, None, nome="Boh")
    receipt_id = await _scontrino(
        fabbrica,
        io,
        datetime(2026, 11, 24, 18, 42),
        {"product_id": pasta},
        {"product_id": pasta},
        {"product_id": altra_pasta},
        {"product_id": senza_gruppo},
        {},
        {"non_prodotto": True},
    )

    async with fabbrica() as session:
        riepilogo = await riepilogo_scontrino(session, user_id=io, receipt_id=receipt_id)
        assert await riepilogo_scontrino(session, user_id=altro, receipt_id=receipt_id) is None
        assert await riepilogo_scontrino(session, user_id=io, receipt_id=uuid.uuid4()) is None

    assert riepilogo is not None
    assert (riepilogo.prodotti, riepilogo.da_riconoscere) == (5, 1)
    assert riepilogo.gruppi == (gruppo, gruppo)  # la pasta comprata due volte è un prodotto
    assert riepilogo.primo is True

    await _scontrino(fabbrica, io, datetime(2026, 11, 25, 9))
    async with fabbrica() as session:
        riepilogo = await riepilogo_scontrino(session, user_id=io, receipt_id=receipt_id)
    assert riepilogo is not None and riepilogo.primo is False


async def test_i_formati_da_chiedere_prima_quelli_in_offerta_poi_i_piu_comprati(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo, in_offerta = await _gruppo(fabbrica, io), await _gruppo(fabbrica, io)
    zeta = await _prodotto(fabbrica, io, gruppo, nome="Zeta")
    alfa = await _prodotto(fabbrica, io, gruppo, nome="Alfa")
    spesso = await _prodotto(fabbrica, io, gruppo, nome="Spesso", stato="rivisto")
    offerto = await _prodotto(fabbrica, io, in_offerta, nome="Offerto")
    # Da non chiedere.
    await _prodotto(fabbrica, io, gruppo, nome="Mai comprato")
    senza_gruppo = await _prodotto(fabbrica, io, None, nome="Senza gruppo")
    certo = await _prodotto(fabbrica, io, gruppo, nome="Certo", dimensione_stimata=False)
    rifiutato = await _prodotto(fabbrica, io, gruppo, nome="Rifiutato", stato="rifiutato")
    senza_formato = await _prodotto(
        fabbrica, io, gruppo, nome="Senza formato", dimensione_originale_quantita=None
    )
    tutti = (zeta, alfa, spesso, offerto, senza_gruppo, certo, rifiutato, senza_formato)
    await _scontrino(fabbrica, io, datetime(2026, 11, 3, 10), *({"product_id": p} for p in tutti))
    await _scontrino(fabbrica, io, datetime(2026, 11, 4, 10), {"product_id": spesso})
    # Due volte nello stesso giorno resta un giorno d'acquisto.
    await _scontrino(fabbrica, io, datetime(2026, 11, 3, 19), {"product_id": zeta})
    valida = {"da": date(2026, 11, 23), "a": date(2026, 11, 29)}
    scaduta = {"da": date(2026, 11, 9), "a": date(2026, 11, 15)}
    await offerta(
        fabbrica, io, await volantino(fabbrica, io, **valida), "P", group_id=in_offerta, **valida
    )
    await offerta(
        fabbrica, io, await volantino(fabbrica, io, **scaduta), "P", group_id=gruppo, **scaduta
    )
    suo = await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), nome="Suo")
    await _scontrino(fabbrica, altro, datetime(2026, 11, 3, 10), {"product_id": suo})

    async with fabbrica() as session:
        letti = await formati_da_confermare(session, user_id=io, oggi=OGGI)
        primo = await formati_da_confermare(session, user_id=io, oggi=OGGI, limite=1)

    assert [f.nome for f in letti] == ["Offerto", "Spesso", "Alfa", "Zeta"]
    assert [f.giorni_di_acquisto for f in letti] == [1, 2, 1, 1]
    assert [f.ha_offerta for f in letti] == [True, False, False, False]
    assert (letti[0].quantita, letti[0].unita, letti[0].a_peso) == (Decimal(1), "kg", False)
    assert primo == letti[:1]


async def test_il_si_su_un_prodotto_auto_conferma_il_formato_e_nient_altro(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    pasta = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    rifiutato = await _prodotto(
        fabbrica, io, await _gruppo(fabbrica, io), stato="rifiutato", nome="No"
    )
    await _scontrino(fabbrica, io, datetime(2026, 11, 3, 10), {"product_id": pasta})
    assert await _osservati(fabbrica, pasta) == 0

    async with fabbrica() as session, session.begin():
        assert await conferma_formato(session, user_id=altro, product_id=pasta) is False
        assert await conferma_formato(session, user_id=io, product_id=rifiutato) is False
        assert await conferma_formato(session, user_id=io, product_id=pasta) is True
        assert await conferma_formato(session, user_id=io, product_id=pasta) is False

    letto = await _letto(fabbrica, pasta)
    assert (letto.stato, letto.dimensione_stimata) == ("auto", False)
    assert (await _letto(fabbrica, rifiutato)).dimensione_stimata is True
    assert await _osservati(fabbrica, pasta) == 1
    async with fabbrica() as session:
        assert pasta in {e.id for e in await elementi_in_revisione(session, user_id=io)}


async def test_il_no_corregge_il_formato_e_lascia_nome_marca_e_attributi(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    pasta = await _prodotto(fabbrica, io, gruppo, attributi=["glutine"])
    banane = await _prodotto(fabbrica, io, gruppo, nome="Banane", marca=None)

    async def correggi(chi: uuid.UUID, quale: uuid.UUID, quantita: str, unita: str, peso=False):
        async with fabbrica() as session, session.begin():
            return await correggi_formato(
                session,
                user_id=chi,
                product_id=quale,
                a_peso=peso,
                quantita=quantita,
                unita=unita,
            )

    assert await correggi(altro, pasta, "500", "g") is False
    assert isinstance(await correggi(io, pasta, "1", "l"), CampoNonValido)
    assert isinstance(await correggi(io, pasta, "", ""), CampoNonValido)
    assert isinstance(await correggi(io, pasta, "tanto", "g"), CampoNonValido)
    assert (await _letto(fabbrica, pasta)).dimensione_stimata is True

    assert await correggi(io, pasta, "500", "g") is True
    assert await correggi(io, banane, "", "", peso=True) is True

    letta = await _letto(fabbrica, pasta)
    assert (letta.nome, letta.marca, list(letta.attributi)) == ("Pasta", "Barilla", ["glutine"])
    assert letta.attributi_verificati is False
    assert letta.dimensione_base == Decimal("0.5")
    assert (letta.stato, letta.dimensione_stimata) == ("rivisto", False)
    letta = await _letto(fabbrica, banane)
    assert (letta.unita_di_vendita, letta.dimensione_base) == ("peso_variabile", None)
