"""Riprova delle offerte valide quando nascono o cambiano gruppi (ticket 09)."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.categorie import Categoria
from spesometro_core.enumerazioni import TipoDurata
from spesometro_core.matching_modello import GruppoNuovo
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.coda import prendi_prossimo
from spesometro_db.matching import abbina_scontrino
from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_db.revisione import cambia_gruppo, sposta_in_gruppo_nuovo
from spesometro_db.volantini import TIPO_MATCHING_OFFERTE_VALIDE, accoda_riprova_offerte
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]
ADESSO = datetime.fromisoformat("2026-12-03T10:00:00+00:00")
RIPROVE = "SELECT stato FROM job WHERE tipo = 'matching_offerte_valide' AND user_id = :u"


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


async def _riprove(fabbrica: Fabbrica, user_id: uuid.UUID) -> list[str]:
    return [r["stato"] for r in await _righe(fabbrica, RIPROVE, u=user_id)]


async def test_al_piu_una_riprova_in_attesa_per_utente(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    for _ in range(2):
        async with fabbrica() as session, session.begin():
            await accoda_riprova_offerte(session, user_id=utente)
    assert await _riprove(fabbrica, utente) == ["pending"]

    # Una già in esecuzione non vede il gruppo nuovo: se ne accoda un'altra.
    assert await prendi_prossimo(fabbrica, [TIPO_MATCHING_OFFERTE_VALIDE], adesso=ADESSO)
    async with fabbrica() as session, session.begin():
        assert await accoda_riprova_offerte(session, user_id=utente)
    assert sorted(await _riprove(fabbrica, utente)) == ["pending", "running"]


async def _scontrino(fabbrica: Fabbrica, user_id: uuid.UUID, testo: str) -> uuid.UUID:
    receipt_id = uuid.uuid4()
    totale = Decimal(len(await _righe(fabbrica, "SELECT id FROM receipt")) + 1)
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 9, 12),
                totale=totale,
            )
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo,
                quantita=Decimal(1),
                prezzo=Decimal("1.00"),
                fonte=Fonte.SCONTRINO.value,
                fonte_id=receipt_id,
            )
        )
    return receipt_id


def _prodotto_nuovo(gruppo: dict[str, Any]) -> Any:
    return risposta_finta(
        {
            "righe": [
                {
                    "riga": 1,
                    "prodotto_id": None,
                    "prodotto_nuovo": {
                        "nome": "Latte parzialmente scremato",
                        "marca": None,
                        "unita_di_vendita": "pezzo",
                        "dimensione": 1,
                        "unita_base": "L",
                        "categoria": "latte e panna",
                        "attributi": [],
                    }
                    | gruppo,
                    "confidenza": 0.9,
                }
            ]
        }
    )


async def test_il_matching_di_uno_scontrino_che_crea_un_gruppo_accoda_la_riprova(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    nuovo = {
        "gruppo_id": None,
        "gruppo_nuovo": {"nome": "latte ps", "tipo_durata": "durata_stimata"},
    }
    primo = await _scontrino(fabbrica, utente, "LATTE PS UHT")
    await abbina_scontrino(
        fabbrica, ProviderFinto([_prodotto_nuovo(nuovo)]), user_id=utente, receipt_id=primo
    )
    assert await _riprove(fabbrica, utente) == ["pending"]

    # Un secondo scontrino con un altro gruppo nuovo: sempre una sola in attesa.
    nuovo["gruppo_nuovo"] = {"nome": "panna", "tipo_durata": "durata_stimata"}
    secondo = await _scontrino(fabbrica, utente, "PANNA FRESCA")
    await abbina_scontrino(
        fabbrica, ProviderFinto([_prodotto_nuovo(nuovo)]), user_id=utente, receipt_id=secondo
    )
    assert await _riprove(fabbrica, utente) == ["pending"]


async def test_il_matching_senza_gruppi_nuovi_non_accoda_nulla(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, "SHOPPER")  # «non prodotto»
    await abbina_scontrino(fabbrica, ProviderFinto([]), user_id=utente, receipt_id=receipt_id)
    assert await _riprove(fabbrica, utente) == []


async def _prodotto_auto(fabbrica: Fabbrica, user_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    async with fabbrica() as session, session.begin():
        gruppo = await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome="Latte",
                categoria="latte e panna",
                unita_base="L",
                tipo_durata="durata_stimata",
            )
            .returning(ProductGroup.id)
        )
        prodotto = await session.scalar(
            insert(Product)
            .values(
                user_id=user_id,
                nome="Latte PS",
                group_id=gruppo,
                unita_di_vendita="pezzo",
                unita_base="L",
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
            .returning(Product.id)
        )
        # In uso (con un alias non rifiutato): solo così è un elemento in revisione.
        await session.execute(
            insert(ProductAlias).values(
                user_id=user_id,
                catena="lidl",
                testo_grezzo=f"LATTE {prodotto}",
                testo_normalizzato=f"latte {prodotto}",
                product_id=prodotto,
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
        )
    return prodotto, gruppo


async def test_la_revisione_che_cambia_o_crea_un_gruppo_accoda_la_riprova(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    prodotto, _ = await _prodotto_auto(fabbrica, utente)
    async with fabbrica() as session, session.begin():
        nuovo = await sposta_in_gruppo_nuovo(
            session,
            user_id=utente,
            product_id=prodotto,
            gruppo=GruppoNuovo("Latte UHT", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 7),
        )
    assert nuovo is not None
    assert await _riprove(fabbrica, utente) == ["pending"]

    async with fabbrica() as session, session.begin():
        await session.execute(text("DELETE FROM job WHERE user_id = :u"), {"u": utente})
    altro, gruppo = await _prodotto_auto(fabbrica, utente)
    async with fabbrica() as session, session.begin():
        assert await cambia_gruppo(session, user_id=utente, product_id=altro, group_id=nuovo)
    assert await _riprove(fabbrica, utente) == ["pending"]
    assert gruppo != nuovo
