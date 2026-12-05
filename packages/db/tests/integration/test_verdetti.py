"""Verdetti delle offerte valide letti dal database (ticket 03 di `verdetto-offerte`)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal

import pytest
from spesometro_core.verdetto import Etichetta, Modo
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.verdetti import offerte_con_verdetto
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

Fabbrica = async_sessionmaker[AsyncSession]
OGGI = date(2026, 12, 3)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _sql(fabbrica: Fabbrica, query: str, **parametri: object) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(text(query), parametri)


async def _utente(fabbrica: Fabbrica, *, carte: tuple[str, ...] = ()) -> uuid.UUID:
    uid = uuid.uuid4()
    await crea_profilo(fabbrica, uid)
    if carte:
        await _sql(
            fabbrica, "UPDATE app_user SET carte_fedelta = :c WHERE id = :u", c=list(carte), u=uid
        )
    return uid


async def _gruppo_al_pezzo_con_acquisti(
    fabbrica: Fabbrica,
    uid: uuid.UUID,
    prezzi: list[tuple[int, str, str]],
    *,
    gid: uuid.UUID | None = None,
    dimensione: str | None = None,
) -> uuid.UUID:
    """Gruppo (nuovo se `gid` manca) e prodotto al pezzo, senza dimensione salvo `dimensione`;
    una riga per (giorno di novembre, prezzo, sconto)."""
    pid = uuid.uuid4()
    if gid is None:
        gid = uuid.uuid4()
        await _sql(
            fabbrica,
            "INSERT INTO product_group (id, user_id, nome, unita_base, tipo_durata)"
            " VALUES (:g, :u, 'pasta', 'pezzo', 'non_deperibile')",
            g=gid,
            u=uid,
        )
    await _sql(
        fabbrica,
        "INSERT INTO product (id, user_id, nome, group_id, unita_di_vendita, unita_base,"
        " dimensione_base, fonte) VALUES (:p, :u, 'pasta', :g, 'pezzo', 'pezzo', :d, 'scontrino')",
        p=pid,
        u=uid,
        g=gid,
        d=None if dimensione is None else Decimal(dimensione),
    )
    for giorno, prezzo, sconto in prezzi:
        rid = uuid.uuid4()
        await _sql(
            fabbrica,
            "INSERT INTO receipt (id, user_id, data_ora, catena, totale)"
            " VALUES (:r, :u, :d, 'lidl', :t)",
            r=rid,
            u=uid,
            d=datetime(2026, 11, giorno, 18, 0),
            t=Decimal(prezzo),
        )
        await _sql(
            fabbrica,
            "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo,"
            " sconto, product_id, fonte) VALUES (:id, :u, :r, 'PASTA', 1, :p, :s, :pid,"
            " 'scontrino')",
            id=uuid.uuid4(),
            u=uid,
            r=rid,
            p=Decimal(prezzo),
            s=Decimal(sconto),
            pid=pid,
        )
    return gid


async def _offerta(
    fabbrica: Fabbrica,
    uid: uuid.UUID,
    gid: uuid.UUID | None,
    *,
    catena: str = "coop",
    prezzo_confezione: str = "0.99",
    prezzo_unitario: str = "1.98",
    condizione: str = "nessuna",
) -> uuid.UUID:
    fid, oid = uuid.uuid4(), uuid.uuid4()
    await _sql(
        fabbrica,
        "INSERT INTO flyer (id, user_id, catena, validita_da, validita_a, tipo, sha256)"
        " VALUES (:f, :u, :c, '2026-12-01', '2026-12-07', 'settimanale', :h)",
        f=fid,
        u=uid,
        c=catena,
        h=uuid.uuid4().hex,
    )
    await _sql(
        fabbrica,
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, group_id, prezzo_confezione,"
        " prezzo_unitario, unita, confezione_quantita, confezione_unita, condizione,"
        " validita_da, validita_a, fonte) VALUES (:o, :u, :f, 'Pasta 500 g', :g, :pc, :pu,"
        " 'kg', 0.5, 'kg', :cond, '2026-12-01', '2026-12-07', 'volantino')",
        o=oid,
        u=uid,
        f=fid,
        g=gid,
        pc=Decimal(prezzo_confezione),
        pu=Decimal(prezzo_unitario),
        cond=condizione,
    )
    return oid


async def test_gruppo_al_pezzo_con_due_acquisti_ha_il_verdetto_a_confezione(
    fabbrica: Fabbrica,
) -> None:
    uid = await _utente(fabbrica)
    gid = await _gruppo_al_pezzo_con_acquisti(
        fabbrica, uid, [(10, "1.29", "0"), (20, "1.29", "0"), (25, "0.50", "0.40")]
    )
    oid = await _offerta(fabbrica, uid, gid)
    [letta] = await offerte_con_verdetto(fabbrica, user_id=uid, oggi=OGGI)
    assert letta.offerta.id == oid
    assert letta.verdetto is not None
    # La riga con sconto non entra: riferimento 1,29, offerta 0,99 a confezione → −23%.
    assert letta.verdetto.prezzo_di_riferimento == Decimal("1.29")
    assert letta.verdetto.etichetta is Etichetta.CONVIENE
    assert letta.verdetto.prezzo_confrontato is not None
    assert letta.verdetto.prezzo_confrontato.modo is Modo.A_CONFEZIONE
    assert letta.verdetto.abbinamento_da_confermare is True


async def test_un_solo_acquisto_storico_insufficiente(fabbrica: Fabbrica) -> None:
    uid = await _utente(fabbrica)
    gid = await _gruppo_al_pezzo_con_acquisti(fabbrica, uid, [(10, "1.29", "0")])
    await _offerta(fabbrica, uid, gid)
    [letta] = await offerte_con_verdetto(fabbrica, user_id=uid, oggi=OGGI)
    assert letta.verdetto is not None
    assert letta.verdetto.etichetta is Etichetta.STORICO_INSUFFICIENTE


async def test_gli_acquisti_di_un_altro_utente_non_contano(fabbrica: Fabbrica) -> None:
    mio, altro = await _utente(fabbrica), await _utente(fabbrica)
    gid = await _gruppo_al_pezzo_con_acquisti(fabbrica, mio, [(10, "1.29", "0")])
    await _gruppo_al_pezzo_con_acquisti(fabbrica, altro, [(10, "9.00", "0"), (20, "9.00", "0")])
    await _offerta(fabbrica, mio, gid)
    [letta] = await offerte_con_verdetto(fabbrica, user_id=mio, oggi=OGGI)
    assert letta.verdetto is not None
    assert letta.verdetto.etichetta is Etichetta.STORICO_INSUFFICIENTE
    assert await offerte_con_verdetto(fabbrica, user_id=altro, oggi=OGGI) == []


async def test_carta_dichiarata_e_minimo_tra_le_catene(fabbrica: Fabbrica) -> None:
    uid = await _utente(fabbrica, carte=("coop",))
    gid = await _gruppo_al_pezzo_con_acquisti(fabbrica, uid, [(10, "1.29", "0"), (20, "1.29", "0")])
    coop = await _offerta(fabbrica, uid, gid, condizione="carta_fedelta", prezzo_unitario="1.80")
    lidl = await _offerta(fabbrica, uid, gid, catena="lidl", prezzo_unitario="2.20")
    lette = {o.offerta.id: o for o in await offerte_con_verdetto(fabbrica, user_id=uid, oggi=OGGI)}
    assert lette[coop].verdetto is not None
    assert lette[coop].verdetto.etichetta is Etichetta.CONVIENE
    assert (lette[coop].piu_bassa_tra_le_catene, lette[lidl].piu_bassa_tra_le_catene) == (
        True,
        False,
    )


async def test_offerta_non_mappata_senza_verdetto(fabbrica: Fabbrica) -> None:
    uid = await _utente(fabbrica)
    await _offerta(fabbrica, uid, None)
    [letta] = await offerte_con_verdetto(fabbrica, user_id=uid, oggi=OGGI)
    assert (letta.verdetto, letta.piu_bassa_tra_le_catene) == (None, False)


async def test_prezzi_a_pezzo_e_a_confezione_dello_stesso_gruppo_non_si_mescolano(
    fabbrica: Fabbrica,
) -> None:
    uid = await _utente(fabbrica)
    gid = await _gruppo_al_pezzo_con_acquisti(fabbrica, uid, [(10, "1.29", "0"), (20, "1.29", "0")])
    # Confezioni da 6 a 2,40: 0,40 a pezzo nella vista. Non devono entrare nella mediana a
    # confezione (sarebbe 0,845 e l'offerta da 0,99 «non conviene»).
    await _gruppo_al_pezzo_con_acquisti(
        fabbrica, uid, [(11, "2.40", "0"), (21, "2.40", "0")], gid=gid, dimensione="6"
    )
    await _offerta(fabbrica, uid, gid)
    [letta] = await offerte_con_verdetto(fabbrica, user_id=uid, oggi=OGGI)
    assert letta.verdetto is not None
    assert letta.verdetto.prezzo_di_riferimento == Decimal("1.29")
    assert letta.verdetto.etichetta is Etichetta.CONVIENE
