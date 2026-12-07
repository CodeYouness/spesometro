"""Letture per la lista ottimizzata (ticket 03 di `lista-ottimizzata`)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal

import pytest
from spesometro_core import Attributo, Catena, TipoEsclusione
from spesometro_core.lista import Esclusione
from spesometro_core.verdetto import Misura
from spesometro_db import create_engine, create_session_factory
from spesometro_db.lista import leggi_dati_per_la_lista
from spesometro_db.magazzino import ricalcola_magazzino, voci_magazzino
from spesometro_db.models import Exclusion, Product
from sqlalchemy import insert, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from packages.db.tests.integration.dati_magazzino import (
    gruppo,
    prodotto,
    riga,
    scontrino,
    utente,
)

Fabbrica = async_sessionmaker[AsyncSession]
OGGI = date(2026, 12, 3)
D = Decimal


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _compra(
    fabbrica: Fabbrica, uid: uuid.UUID, pid: uuid.UUID, giorno: int, catena: str, prezzo: str
) -> None:
    rid = await scontrino(fabbrica, uid, data_ora=datetime(2026, 11, giorno, 18), catena=catena)
    await riga(fabbrica, uid, rid, pid, prezzo=D(prezzo))


async def _offerta_eurospin(fabbrica: Fabbrica, uid: uuid.UUID, gid: uuid.UUID) -> uuid.UUID:
    fid, oid = uuid.uuid4(), uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO flyer (id, user_id, catena, validita_da, validita_a, tipo, sha256)"
                " VALUES (:f, :u, 'eurospin', '2026-12-01', '2026-12-07', 'settimanale', :h)"
            ),
            {"f": fid, "u": uid, "h": uuid.uuid4().hex},
        )
        await session.execute(
            text(
                "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, group_id,"
                " prezzo_confezione, prezzo_unitario, unita, confezione_quantita,"
                " confezione_unita, condizione, quantita_minima, validita_da, validita_a, fonte)"
                " VALUES (:o, :u, :f, 'Latte 1 L', :g, 0.80, 0.80, 'L', 1, 'L',"
                " 'multi_acquisto', 3, '2026-12-01', '2026-12-07', 'volantino')"
            ),
            {"o": oid, "u": uid, "f": fid, "g": gid},
        )
    return oid


async def _dati(fabbrica: Fabbrica, uid: uuid.UUID, **modifiche: object):
    async with fabbrica() as session, session.begin():
        await ricalcola_magazzino(session, user_id=uid, oggi=OGGI)
    async with fabbrica() as session:
        voci = await voci_magazzino(session, user_id=uid)
    return await leggi_dati_per_la_lista(
        fabbrica,
        user_id=uid,
        voci=voci,
        oggi=OGGI,
        **modifiche,  # type: ignore[arg-type]
    )


async def test_prezzi_per_catena_offerte_e_preferenze(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    gid = await gruppo(fabbrica, uid)
    pid = await prodotto(fabbrica, uid, gid)
    await _compra(fabbrica, uid, pid, 1, "coop", "1.00")
    await _compra(fabbrica, uid, pid, 10, "coop", "1.20")
    await _compra(fabbrica, uid, pid, 20, "lidl", "0.95")
    oid = await _offerta_eurospin(fabbrica, uid, gid)
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Product)
            .where(Product.id == pid)
            .values(attributi=[Attributo.GLUTINE.value], attributi_verificati=True)
        )
        await session.execute(
            insert(Exclusion).values(
                user_id=uid, attributo=Attributo.MAIALE.value, tipo=TipoEsclusione.DIETA.value
            )
        )

    # Rumore: un altro utente con prezzi diversi.
    altro = await utente(fabbrica)
    g2 = await gruppo(fabbrica, altro)
    p2 = await prodotto(fabbrica, altro, g2)
    await _compra(fabbrica, altro, p2, 5, "coop", "9.00")

    dati = await _dati(fabbrica, uid)
    assert dati.preferenze.max_negozi == 2
    assert dati.preferenze.risparmio_minimo_per_negozio == D("5")
    assert dati.preferenze.scorta_sconto_minimo == D("0.20")
    assert dati.preferenze.esclusioni == (Esclusione(Attributo.MAIALE, TipoEsclusione.DIETA),)
    assert dati.giorni_di_spesa == [
        (date(2026, 11, 1), Catena.COOP),
        (date(2026, 11, 10), Catena.COOP),
        (date(2026, 11, 20), Catena.LIDL),
    ]
    (g,) = dati.gruppi
    assert g.group_id == gid
    assert g.ultimi_pagati == {
        Catena.COOP: {Misura.L: D("1.20")},
        Catena.LIDL: {Misura.L: D("0.95")},
    }
    assert g.riferimenti[Misura.L] == D("1.00")
    (offerta,) = g.offerte[Catena.EUROSPIN]
    assert offerta.chiave == oid
    assert offerta.quantita_minima == 3
    assert offerta.confezione_in_unita_base == D("1")
    # Offerta senza prodotto: gli attributi sono quelli dei prodotti del gruppo.
    assert offerta.attributi == frozenset({Attributo.GLUTINE})
    assert offerta.attributi_verificati is True
    assert g.tasso_consumo is not None and g.tasso_consumo > 0
    assert g.durata_tipica_giorni == 7


async def test_modifiche_dell_utente(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    gid = await gruppo(fabbrica, uid)
    pid = await prodotto(fabbrica, uid, gid)
    await _compra(fabbrica, uid, pid, 1, "coop", "1.00")
    cambiata = await _dati(fabbrica, uid, quantita_cambiate={gid: D("4")})
    assert cambiata.gruppi[0].quantita == D("4")
    tolto = await _dati(fabbrica, uid, tolti=[gid])
    assert tolto.gruppi == []


async def test_utente_senza_scontrini(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    dati = await _dati(fabbrica, uid)
    assert (dati.giorni_di_spesa, dati.gruppi) == ([], [])
