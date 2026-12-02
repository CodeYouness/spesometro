"""Alias esatto (ticket 09): una riga già vista nella stessa catena ritrova il suo prodotto senza
modello.

Stesso utente, stessa catena, stesso testo grezzo, alias non rifiutato (anche `auto`, ADR 0021
punto 4). Righe sintetiche, mai righe reali (ADR 0011).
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

LATTE_TESTO = "LATTE PS UHT 1L"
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
    fabbrica: Fabbrica, user_id: uuid.UUID, righe: list[str], *, catena: str = "lidl"
) -> uuid.UUID:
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
                }
                for testo in righe
            ],
        )
    return receipt_id


def _nuovo(riga: int, nome: str, *, confidenza: float = 0.9) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": "L",
            "categoria": "latte e panna",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "durata_stimata"},
        },
        "confidenza": confidenza,
    }


def _risposta(*righe: dict[str, Any]) -> Any:
    return risposta_finta({"righe": list(righe)})


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _abbina(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> EsitoMatching:
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    return esito


async def _prodotto_di(fabbrica: Fabbrica, receipt_id: uuid.UUID, testo: str) -> uuid.UUID | None:
    (riga,) = await _righe(
        fabbrica,
        "SELECT product_id FROM receipt_line WHERE receipt_id = :r AND testo_grezzo = :t",
        r=receipt_id,
        t=testo,
    )
    return riga["product_id"]


async def _primo_scontrino(fabbrica: Fabbrica, utente: uuid.UUID, **opzioni: Any) -> uuid.UUID:
    """Uno scontrino col latte, abbinato dal modello: nasce l'alias `auto` (confidenza 0,9)."""
    receipt_id = await _scontrino(fabbrica, utente, [LATTE_TESTO], **opzioni)
    await _abbina(fabbrica, ProviderFinto([_risposta(_nuovo(1, "Latte"))]), utente, receipt_id)
    return receipt_id


async def test_la_stessa_riga_nel_secondo_scontrino_va_all_alias_senza_chiamare_il_modello(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    primo = await _primo_scontrino(fabbrica, utente)
    secondo = await _scontrino(fabbrica, utente, [LATTE_TESTO])
    provider = ProviderFinto([])

    esito = await _abbina(fabbrica, provider, utente, secondo)

    assert provider.chiamate == []
    assert esito.costo_usd == 0
    prodotto = await _prodotto_di(fabbrica, primo, LATTE_TESTO)
    assert prodotto is not None
    assert await _prodotto_di(fabbrica, secondo, LATTE_TESTO) == prodotto
    (riga,) = esito.righe
    assert riga.passo is Passo.ALIAS
    assert riga.product_id == prodotto
    assert riga.group_id is not None
    # Nessun alias nuovo e nessun prodotto nuovo.
    (conteggi,) = await _righe(
        fabbrica,
        "SELECT (SELECT count(*) FROM product) AS prodotti,"
        " (SELECT count(*) FROM product_alias) AS alias",
    )
    assert (conteggi["prodotti"], conteggi["alias"]) == (1, 1)


async def _esegui(fabbrica: Fabbrica, query: str, **parametri: Any) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(text(query), parametri)


@pytest.mark.parametrize(
    ("stato", "confidenza"), [("auto", Decimal("0.900")), ("rivisto", Decimal(1))]
)
async def test_un_alias_auto_porta_la_sua_confidenza_e_uno_rivisto_vale_uno(
    fabbrica: Fabbrica, utente: uuid.UUID, stato: str, confidenza: Decimal
) -> None:
    await _primo_scontrino(fabbrica, utente)
    await _esegui(fabbrica, "UPDATE product_alias SET stato = :stato", stato=stato)
    secondo = await _scontrino(fabbrica, utente, [LATTE_TESTO])

    esito = await _abbina(fabbrica, ProviderFinto([]), utente, secondo)

    (riga,) = esito.righe
    assert riga.passo is Passo.ALIAS
    assert riga.confidenza == confidenza


async def test_un_alias_rifiutato_non_abbina_e_la_riga_va_avanti(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _primo_scontrino(fabbrica, utente)
    await _esegui(fabbrica, "UPDATE product_alias SET stato = 'rifiutato'")
    secondo = await _scontrino(fabbrica, utente, [LATTE_TESTO])
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte UHT"))])

    esito = await _abbina(fabbrica, provider, utente, secondo)

    assert len(provider.chiamate) == 1
    (riga,) = esito.righe
    assert riga.passo is not Passo.ALIAS
    assert riga.passo is not None


async def test_la_stessa_riga_in_un_altra_catena_non_usa_l_alias(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _primo_scontrino(fabbrica, utente, catena="lidl")
    secondo = await _scontrino(fabbrica, utente, [LATTE_TESTO], catena="eurospin")
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte UHT"))])

    esito = await _abbina(fabbrica, provider, utente, secondo)

    assert len(provider.chiamate) == 1
    (riga,) = esito.righe
    assert riga.passo is not Passo.ALIAS


async def test_l_alias_di_un_altro_utente_non_vale(fabbrica: Fabbrica, utente: uuid.UUID) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    await _primo_scontrino(fabbrica, altro)
    mio = await _scontrino(fabbrica, utente, [LATTE_TESTO])
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte UHT"))])

    esito = await _abbina(fabbrica, provider, utente, mio)

    assert len(provider.chiamate) == 1
    (riga,) = esito.righe
    assert riga.passo is Passo.MODELLO_NUOVO
    prodotto = await _prodotto_di(fabbrica, mio, LATTE_TESTO)
    (proprietario,) = await _righe(
        fabbrica, "SELECT user_id FROM product WHERE id = :id", id=prodotto
    )
    assert proprietario["user_id"] == utente
