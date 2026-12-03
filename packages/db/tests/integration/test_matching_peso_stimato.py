"""Il «peso variabile» proposto dal modello per un prodotto nuovo (revisione della feature).

Il formato stampato sulla riga vince sulla proposta del modello; senza formato e con quantità
intera la natura a peso è una stima: il prodotto nasce con `dimensione_stimata` e il suo prezzo
non entra in `price_observation` finché una persona non conferma. Righe sintetiche (ADR 0011).
"""

import itertools
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import abbina_scontrino
from spesometro_db.models import Receipt, ReceiptLine
from spesometro_db.revisione import conferma_prodotto
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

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


def _a_peso(nome: str) -> dict[str, Any]:
    """La risposta del modello: un prodotto nuovo a peso variabile, al kg, senza dimensione."""
    return {
        "riga": 1,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "peso_variabile",
            "dimensione": None,
            "unita_base": "kg",
            "categoria": "verdura",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "durata_stimata"},
        },
        "confidenza": 0.8,
    }


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _abbina_una(
    fabbrica: Fabbrica, user_id: uuid.UUID, testo: str, quantita: str, nome: str
) -> RowMapping:
    """Uno scontrino con la sola riga `testo`, abbinata dal modello «a peso»: il prodotto nato."""
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 9) + timedelta(minutes=next(_MINUTI)),
                totale=Decimal("2.00"),
            )
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo,
                quantita=Decimal(quantita),
                prezzo=Decimal("2.00"),
                fonte=Fonte.SCONTRINO.value,
                fonte_id=receipt_id,
            )
        )
    provider = ProviderFinto([risposta_finta({"righe": [_a_peso(nome)]})])
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    (riga,) = esito.righe
    (prodotto,) = await _righe(fabbrica, "SELECT * FROM product WHERE id = :id", id=riga.product_id)
    return prodotto


async def _nel_prezzo_di_riferimento(fabbrica: Fabbrica, product_id: uuid.UUID) -> bool:
    return bool(
        await _righe(
            fabbrica, "SELECT 1 FROM price_observation WHERE product_id = :id", id=product_id
        )
    )


async def test_il_formato_stampato_fa_nascere_una_confezione_anche_se_il_modello_dice_a_peso(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    prodotto = await _abbina_una(fabbrica, utente, "POMODORINI 500G", "1", "Pomodorini")

    assert prodotto["unita_di_vendita"] == "pezzo"
    assert (prodotto["unita_base"], prodotto["dimensione_base"]) == ("kg", Decimal("0.500"))
    assert prodotto["dimensione_originale_unita"] == "g"
    assert prodotto["dimensione_originale_quantita"] == Decimal(500)
    assert prodotto["dimensione_stimata"] is False


async def test_a_quantita_intera_il_peso_variabile_del_modello_e_stimato_fino_alla_conferma(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    prodotto = await _abbina_una(fabbrica, utente, "FINOCCHI", "1", "Finocchi")

    assert prodotto["unita_di_vendita"] == "peso_variabile"
    assert prodotto["dimensione_base"] is None
    assert prodotto["dimensione_stimata"] is True
    assert not await _nel_prezzo_di_riferimento(fabbrica, prodotto["id"])

    async with fabbrica() as session, session.begin():
        assert await conferma_prodotto(session, user_id=utente, product_id=prodotto["id"])

    assert await _nel_prezzo_di_riferimento(fabbrica, prodotto["id"])


async def test_a_quantita_con_decimali_il_peso_e_certo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    prodotto = await _abbina_una(fabbrica, utente, "FINOCCHI", "0.750", "Finocchi")

    assert prodotto["unita_di_vendita"] == "peso_variabile"
    assert prodotto["dimensione_stimata"] is False
    assert await _nel_prezzo_di_riferimento(fabbrica, prodotto["id"])
