"""Indice dei prezzi personale letto dal database (ADR 0043)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_core.indice_prezzi import AndamentoPrezzi
from spesometro_db import create_engine, create_session_factory
from spesometro_db.indice_prezzi import andamento_dell_utente
from spesometro_db.models import ReceiptLine
from sqlalchemy import update

from packages.db.tests.integration.dati_magazzino import (
    Fabbrica,
    gruppo,
    prodotto,
    riga,
    scontrino,
    utente,
)

D = Decimal
OGGI = date(2026, 12, 28)
ALLORA = datetime(2026, 8, 3, 18)
ADESSO = datetime(2026, 12, 20, 18)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _due_acquisti(
    fabbrica: Fabbrica, uid: uuid.UUID, pid: uuid.UUID, allora: str, adesso: str
) -> list[uuid.UUID]:
    """Un pezzo di `pid` nei due periodi, a questi prezzi; gli id delle righe."""
    righe = []
    for quando, prezzo in ((ALLORA, allora), (ADESSO, adesso)):
        rid = await scontrino(fabbrica, uid, data_ora=quando)
        righe.append(await riga(fabbrica, uid, rid, pid, prezzo=D(prezzo)))
    return righe


async def _cinque_gruppi(fabbrica: Fabbrica, uid: uuid.UUID, adesso: str = "1.10") -> None:
    for i in range(5):
        gid = await gruppo(fabbrica, uid, nome=f"gruppo {i}")
        pid = await prodotto(fabbrica, uid, gid, nome=f"prodotto {i}")
        await _due_acquisti(fabbrica, uid, pid, "1.00", adesso)


async def _andamento(fabbrica: Fabbrica, uid: uuid.UUID) -> AndamentoPrezzi:
    risultato = await andamento_dell_utente(fabbrica, user_id=uid, oggi=OGGI)
    assert isinstance(risultato, AndamentoPrezzi)
    return risultato


async def test_l_indice_dagli_scontrini_e_solo_dai_propri(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    await _cinque_gruppi(fabbrica, uid)
    await _cinque_gruppi(fabbrica, altro, adesso="1.90")

    andamento = await _andamento(fabbrica, uid)

    assert andamento.indice is not None
    assert andamento.indice.paniere.variazione == D("0.10")
    assert andamento.copertura == 1
    assert len(andamento.gruppi) == 5
    assert await andamento_dell_utente(fabbrica, user_id=uuid.uuid4(), oggi=OGGI) is None


async def test_un_formato_stimato_o_mancante_si_confronta(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    gid = await gruppo(fabbrica, uid, nome="pasta", unita_base="kg")
    stimato = await prodotto(fabbrica, uid, gid, nome="stimato", dimensione_stimata=True)
    senza = await prodotto(fabbrica, uid, gid, nome="senza", dimensione_base=None)
    for pid in (stimato, senza):
        await _due_acquisti(fabbrica, uid, pid, "1.00", "1.20")

    [pasta] = (await _andamento(fabbrica, uid)).gruppi

    assert [c.prodotto.nome for c in pasta.confronti] == ["senza", "stimato"]
    assert pasta.non_rivisto  # prodotti `auto`


async def test_cosa_conta_nella_copertura(fabbrica: Fabbrica) -> None:
    """Da abbinare, senza gruppo, riga e prodotto rifiutati: nella spesa ma non nei confronti;
    «non prodotto»: da nessuna parte."""
    uid = await utente(fabbrica)
    await _cinque_gruppi(fabbrica, uid)
    gid = await gruppo(fabbrica, uid, nome="altro")
    await _due_acquisti(
        fabbrica, uid, await prodotto(fabbrica, uid, None, nome="senza gruppo"), "1.00", "1.50"
    )
    rifiutato = await prodotto(fabbrica, uid, gid, nome="rifiutato", stato="rifiutato")
    await _due_acquisti(fabbrica, uid, rifiutato, "1.00", "1.50")
    righe = await _due_acquisti(
        fabbrica, uid, await prodotto(fabbrica, uid, gid, nome="riga rifiutata"), "1.00", "1.50"
    )
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(ReceiptLine).where(ReceiptLine.id.in_(righe)).values(stato="rifiutato")
        )
    rid = await scontrino(fabbrica, uid, data_ora=ALLORA + timedelta(days=1))
    await riga(fabbrica, uid, rid, None, prezzo=D("2.00"))
    await riga(fabbrica, uid, rid, None, prezzo=D("9.00"), non_prodotto=True)

    andamento = await _andamento(fabbrica, uid)

    assert len(andamento.gruppi) == 5
    assert andamento.copertura == D("0.5")  # 5 € su 10
