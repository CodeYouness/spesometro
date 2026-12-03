"""Righe «non prodotto» che sono prodotti: la forzatura dell'utente e l'alias esatto vincono
sulla regola.

`receipt_line.prodotto_forzato` vero (l'utente ha detto «è un prodotto»): la riga prosegue coi
passi normali. Un alias esatto non rifiutato (utente, catena, testo grezzo) porta la riga al suo
prodotto anche se la regola la riconosce come «non prodotto»; i trigrammi no. Righe sintetiche,
mai righe reali (ADR 0011).
"""

import itertools
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.decisione_matching import Passo
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, abbina_scontrino
from spesometro_db.models import Receipt, ReceiptLine
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

GELO = "SACCHETTI GELO"
# Un orario diverso per ogni scontrino: la chiave naturale del `Receipt` è unica.
_MINUTI = itertools.count()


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


async def _scontrino(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    righe: list[tuple[str, bool]],
    *,
    catena: str = "lidl",
) -> uuid.UUID:
    """Uno scontrino con le `righe` (testo grezzo, forzata), tutte da abbinare."""
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena=catena,
                data_ora=datetime(2026, 11, 2, 9) + timedelta(minutes=next(_MINUTI)),
                totale=Decimal("10.09"),
            )
        )
        await session.execute(
            insert(ReceiptLine),
            [
                {
                    "user_id": user_id,
                    "receipt_id": receipt_id,
                    "testo_grezzo": testo,
                    "quantita": Decimal(1),
                    "prezzo": Decimal("1.00"),
                    "fonte": Fonte.SCONTRINO.value,
                    "fonte_id": receipt_id,
                    "prodotto_forzato": forzata,
                }
                for testo, forzata in righe
            ],
        )
    return receipt_id


def _nuovo(riga: int, nome: str) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": "pezzo",
            "categoria": "carta e monouso",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "non_deperibile"},
        },
        "confidenza": 0.9,
    }


def _risposta(*righe: dict[str, Any]) -> Any:
    return risposta_finta({"righe": list(righe)})


async def _abbina(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> EsitoMatching:
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    return esito


async def _righe(fabbrica: Fabbrica, receipt_id: uuid.UUID) -> list[RowMapping]:
    async with fabbrica() as session:
        query = text(
            "SELECT id, testo_grezzo, product_id, non_prodotto FROM receipt_line"
            " WHERE receipt_id = :r ORDER BY testo_grezzo, id"
        )
        return list((await session.execute(query, {"r": receipt_id})).mappings().all())


async def _primo_gelo(fabbrica: Fabbrica, utente: uuid.UUID, **opzioni: Any) -> uuid.UUID:
    """Uno scontrino con la riga forzata: il modello crea il prodotto e nasce l'alias `auto`."""
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, True)], **opzioni)
    provider = ProviderFinto([_risposta(_nuovo(1, "Sacchetti per il ghiaccio"))])
    await _abbina(fabbrica, provider, utente, receipt_id)
    ((riga),) = await _righe(fabbrica, receipt_id)
    assert riga["product_id"] is not None
    return riga["product_id"]


async def test_una_riga_forzata_non_si_mette_da_parte_e_va_al_modello(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, True), ("SHOPPER", False)])
    provider = ProviderFinto([_risposta(_nuovo(1, "Sacchetti per il ghiaccio"))])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    gelo, shopper = await _righe(fabbrica, receipt_id)
    assert (gelo["non_prodotto"], gelo["product_id"] is not None) == (False, True)
    assert (shopper["non_prodotto"], shopper["product_id"]) == (True, None)
    assert GELO in provider.chiamate[0].prompt
    assert "SHOPPER" not in provider.chiamate[0].prompt
    passi = {r.receipt_line_id: r.passo for r in esito.righe}
    assert passi == {gelo["id"]: Passo.MODELLO_NUOVO, shopper["id"]: Passo.NON_PRODOTTO}


async def test_una_riga_forzata_basta_per_tutte_le_righe_con_lo_stesso_testo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, False), (GELO, True)])
    provider = ProviderFinto([_risposta(_nuovo(1, "Sacchetti per il ghiaccio"))])

    await _abbina(fabbrica, provider, utente, receipt_id)

    prima, seconda = await _righe(fabbrica, receipt_id)
    assert prima["product_id"] is not None
    assert prima["product_id"] == seconda["product_id"]
    assert not prima["non_prodotto"] and not seconda["non_prodotto"]


async def test_l_alias_esatto_vince_sulla_regola_negli_scontrini_dopo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    prodotto = await _primo_gelo(fabbrica, utente)
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, False)])
    provider = ProviderFinto([])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    ((riga),) = await _righe(fabbrica, receipt_id)
    assert (riga["non_prodotto"], riga["product_id"]) == (False, prodotto)
    assert [r.passo for r in esito.righe] == [Passo.ALIAS]
    assert provider.chiamate == []


async def test_senza_alias_della_stessa_catena_la_regola_mette_da_parte(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _primo_gelo(fabbrica, utente, catena="coop")
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, False)])

    esito = await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)

    ((riga),) = await _righe(fabbrica, receipt_id)
    assert (riga["non_prodotto"], riga["product_id"]) == (True, None)
    assert [r.passo for r in esito.righe] == [Passo.NON_PRODOTTO]


async def test_un_alias_rifiutato_non_vince_sulla_regola(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _primo_gelo(fabbrica, utente)
    async with fabbrica() as session, session.begin():
        await session.execute(text("UPDATE product_alias SET stato = 'rifiutato'"))
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, False)])

    await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)

    ((riga),) = await _righe(fabbrica, receipt_id)
    assert (riga["non_prodotto"], riga["product_id"]) == (True, None)


async def test_un_testo_solo_simile_all_alias_resta_da_parte(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _primo_gelo(fabbrica, utente)
    receipt_id = await _scontrino(fabbrica, utente, [("SACCHETTI GELO GRANDI", False)])

    await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)

    ((riga),) = await _righe(fabbrica, receipt_id)
    assert (riga["non_prodotto"], riga["product_id"]) == (True, None)


async def test_l_alias_di_un_altro_utente_non_vince_sulla_regola(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    await _primo_gelo(fabbrica, altro)
    receipt_id = await _scontrino(fabbrica, utente, [(GELO, False)])

    await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)

    ((riga),) = await _righe(fabbrica, receipt_id)
    assert (riga["non_prodotto"], riga["product_id"]) == (True, None)
