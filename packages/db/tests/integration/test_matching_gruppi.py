"""Gruppi esistenti come candidati (ticket 12): un prodotto nuovo entra in un gruppo che c'è già.

Al modello vanno tutti i gruppi dell'utente (nome, categoria, `unità_base`); sceglie lui, tra i
gruppi o «nuovo gruppo». Il formato non è un criterio di gruppo (ADR 0021, punto 7); la sola
regola è la `unità_base` (ADR 0014, punto 9), controllata dopo la risposta. Righe sintetiche
(ADR 0011).
"""

import itertools
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.decisione_matching import Passo
from spesometro_core.matching_modello import MotivoRigaNonValida
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, abbina_scontrino
from spesometro_db.models import ProductGroup, Receipt, ReceiptLine
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

# Un orario diverso per ogni scontrino: la chiave naturale del `Receipt` è unica.
_MINUTI = itertools.count()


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


@pytest.fixture
async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    return await _utente(fabbrica)


async def _gruppo(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    nome: str,
    *,
    categoria: str = "latte e panna",
    unita_base: str = "L",
    formato: str | None = None,
) -> uuid.UUID:
    group_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(ProductGroup).values(
                id=group_id,
                user_id=user_id,
                nome=nome,
                categoria=categoria,
                unita_base=unita_base,
                formato_riferimento=None if formato is None else Decimal(formato),
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
        )
    return group_id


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


def _nuovo(
    riga: int,
    nome: str,
    *,
    gruppo_id: str | None = None,
    unita_base: str = "L",
    categoria: str = "latte e panna",
    confidenza: float = 0.8,
) -> dict[str, Any]:
    """Un prodotto nuovo nel gruppo `gruppo_id` (id corto `g<n>`), o in un gruppo nuovo."""
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": unita_base,
            "categoria": categoria,
            "attributi": [],
            "gruppo_id": gruppo_id,
            "gruppo_nuovo": (
                None if gruppo_id else {"nome": nome, "tipo_durata": "durata_stimata"}
            ),
        },
        "confidenza": confidenza,
    }


def _risposta(*righe: dict[str, Any]) -> Any:
    return risposta_finta({"righe": list(righe)})


def _ingresso(provider: ProviderFinto) -> dict[str, Any]:
    """I dati mandati al modello nella prima chiamata: il JSON dopo `DATI:` del prompt."""
    return json.loads(provider.chiamate[0].prompt.rsplit("DATI:\n", 1)[1])


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _abbina(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> EsitoMatching:
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    return esito


async def _numero_gruppi(fabbrica: Fabbrica) -> int:
    (riga,) = await _righe(fabbrica, "SELECT count(*) AS n FROM product_group")
    return riga["n"]


LATTE_LIDL = "LATTE PS UHT 1L"


async def test_un_prodotto_nuovo_per_cui_il_modello_sceglie_un_gruppo_esistente_vi_entra(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Il gruppo è nato da un prodotto di un'altra catena.
    latte = await _gruppo(fabbrica, utente, "latte parzialmente scremato UHT", formato="1")
    receipt_id = await _scontrino(fabbrica, utente, [LATTE_LIDL])
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte PS UHT", gruppo_id="g1"))])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    (riga,) = esito.righe
    assert riga.passo is Passo.MODELLO_NUOVO
    assert riga.group_id == latte
    (prodotto,) = await _righe(fabbrica, "SELECT * FROM product")
    assert prodotto["group_id"] == latte
    assert (prodotto["stato"], prodotto["confidenza"]) == ("auto", Decimal("0.800"))
    assert await _numero_gruppi(fabbrica) == 1


async def test_un_prodotto_di_formato_diverso_entra_nello_stesso_gruppo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    latte = await _gruppo(fabbrica, utente, "latte parzialmente scremato UHT", formato="1")
    receipt_id = await _scontrino(fabbrica, utente, ["LATTE PS UHT 500ML"])
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte PS UHT", gruppo_id="g1"))])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    (riga,) = esito.righe
    assert riga.group_id == latte
    (prodotto,) = await _righe(fabbrica, "SELECT * FROM product")
    assert prodotto["group_id"] == latte
    assert prodotto["dimensione_base"] == Decimal("0.500")
    # Il gruppo non cambia: formato di riferimento e numero di gruppi restano.
    (gruppo,) = await _righe(fabbrica, "SELECT * FROM product_group")
    assert gruppo["formato_riferimento"] == Decimal(1)


async def test_il_modello_riceve_tutti_i_gruppi_dell_utente_e_nessuno_dell_altro(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _gruppo(fabbrica, utente, "latte parzialmente scremato UHT")
    await _gruppo(fabbrica, utente, "banane", categoria="frutta", unita_base="kg")
    await _gruppo(fabbrica, utente, "vecchio gruppo", categoria="fuori lista", unita_base="pezzo")
    altro = await _utente(fabbrica)
    await _gruppo(fabbrica, altro, "gruppo dell'altro utente")
    receipt_id = await _scontrino(fabbrica, utente, [LATTE_LIDL])
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte PS UHT", gruppo_id="g2"))])

    await _abbina(fabbrica, provider, utente, receipt_id)

    assert _ingresso(provider)["gruppi"] == [
        {"id": "g1", "nome": "banane", "categoria": "frutta", "unita_base": "kg"},
        {
            "id": "g2",
            "nome": "latte parzialmente scremato UHT",
            "categoria": "latte e panna",
            "unita_base": "L",
        },
        {"id": "g3", "nome": "vecchio gruppo", "categoria": None, "unita_base": "pezzo"},
    ]
    assert "altro utente" not in provider.chiamate[0].prompt


async def test_un_gruppo_con_altra_unita_base_lascia_la_riga_da_abbinare_e_le_altre_no(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _gruppo(fabbrica, utente, "latte parzialmente scremato UHT", formato="1")
    receipt_id = await _scontrino(fabbrica, utente, ["MOZZARELLA", "PANNA DA CUCINA"])
    provider = ProviderFinto(
        [
            _risposta(
                # Mozzarella al kg nel gruppo del latte, in litri: non valida.
                _nuovo(1, "Mozzarella", gruppo_id="g1", unita_base="kg", categoria="formaggi"),
                _nuovo(2, "Panna da cucina", gruppo_id="g1"),
            )
        ]
    )

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert [(r.passo, r.motivo) for r in esito.righe] == [
        (None, MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO),
        (Passo.MODELLO_NUOVO, None),
    ]
    (mozzarella,) = await _righe(
        fabbrica, "SELECT product_id FROM receipt_line WHERE testo_grezzo = 'MOZZARELLA'"
    )
    assert mozzarella["product_id"] is None
    assert await _numero_gruppi(fabbrica) == 1


async def test_un_gruppo_inesistente_o_dell_altro_utente_lascia_la_riga_da_abbinare(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _gruppo(fabbrica, utente, "latte parzialmente scremato UHT")
    altro = await _utente(fabbrica)
    dell_altro = await _gruppo(fabbrica, altro, "latte intero")
    receipt_id = await _scontrino(fabbrica, utente, ["LATTE INTERO", "PANNA DA CUCINA"])
    provider = ProviderFinto(
        [
            _risposta(
                _nuovo(1, "Latte intero", gruppo_id=str(dell_altro)),
                _nuovo(2, "Panna da cucina", gruppo_id="g7"),
            )
        ]
    )

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert [(r.passo, r.motivo) for r in esito.righe] == [
        (None, MotivoRigaNonValida.GRUPPO_NON_CANDIDATO),
        (None, MotivoRigaNonValida.GRUPPO_NON_CANDIDATO),
    ]
    (prodotti,) = await _righe(fabbrica, "SELECT count(*) AS n FROM product")
    assert prodotti["n"] == 0
