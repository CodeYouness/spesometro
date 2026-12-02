"""Zona grigia (ticket 11): il modello sceglie tra i candidati a trigrammi o «prodotto nuovo».

Tra soglia bassa e alta la riga va al modello con i suoi candidati (id, nome, marca, formato,
gruppo); sotto la bassa senza candidati. Righe di zona grigia e righe nuove viaggiano nella
stessa chiamata. Il catalogo è scritto direttamente nel database; righe sintetiche (ADR 0011).

Somiglianze di riferimento (`pg_trgm`, misurate): «biscotti frollini cacao 350g» ~ «biscotti
frollini 350g» 0,793 (zona grigia); «latte intero uht 1l» ~ «latte parzialmente scremato uht 1l»
0,35 (sotto la bassa).
"""

import itertools
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.decisione_matching import Passo
from spesometro_core.matching_modello import MotivoRigaNonValida
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, EsitoRigaMatching, abbina_scontrino
from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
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


async def _prodotto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    nome: str,
    *,
    alias: Sequence[tuple[str, str, str]] = (),
    marca: str | None = None,
    unita_base: str = "pezzo",
    dimensione: str | None = None,
) -> uuid.UUID:
    """Un `Product` `auto` col suo gruppo e gli alias (catena, testo grezzo, normalizzato)."""
    product_id, group_id = uuid.uuid4(), uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(ProductGroup).values(
                id=group_id,
                user_id=user_id,
                nome=nome,
                categoria="altro",
                unita_base=unita_base,
                tipo_durata="durata_stimata",
            )
        )
        await session.execute(
            insert(Product).values(
                id=product_id,
                user_id=user_id,
                nome=nome,
                marca=marca,
                group_id=group_id,
                unita_di_vendita="pezzo",
                unita_base=unita_base,
                dimensione_base=None if dimensione is None else Decimal(dimensione),
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
        )
        for catena, grezzo, normalizzato in alias:
            await session.execute(
                insert(ProductAlias).values(
                    user_id=user_id,
                    catena=catena,
                    testo_grezzo=grezzo,
                    testo_normalizzato=normalizzato,
                    product_id=product_id,
                    fonte=Fonte.SCONTRINO.value,
                    confidenza=Decimal("0.9"),
                )
            )
    return product_id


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


def _nuovo(riga: int, nome: str, *, unita_base: str = "pezzo") -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": unita_base,
            "categoria": "altro",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "durata_stimata"},
        },
        "confidenza": 0.8,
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


async def _unica(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, testo: str, **opzioni: Any
) -> EsitoRigaMatching:
    """Abbina uno scontrino con la sola riga `testo` e ne restituisce l'esito."""
    receipt_id = await _scontrino(fabbrica, user_id, [testo], **opzioni)
    (riga,) = (await _abbina(fabbrica, provider, user_id, receipt_id)).righe
    return riga


def _scelta(riga: int, prodotto_id: str, *, confidenza: float = 0.7) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": prodotto_id,
        "prodotto_nuovo": None,
        "confidenza": confidenza,
    }


def _ingresso(provider: ProviderFinto) -> dict[str, Any]:
    """I dati mandati al modello nella prima chiamata: il JSON dopo `DATI:` del prompt."""
    return json.loads(provider.chiamate[0].prompt.rsplit("DATI:\n", 1)[1])


BISCOTTI_LIDL = ("lidl", "BISCOTTI FROLLINI 350G", "biscotti frollini 350g")
CACAO = "BISCOTTI FROLLINI CACAO 350G"


async def test_una_riga_in_zona_grigia_va_al_modello_coi_candidati_e_la_scelta_la_abbina(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    biscotti = await _prodotto(
        fabbrica,
        utente,
        "Frollini",
        alias=[BISCOTTI_LIDL],
        marca="Mulino",
        unita_base="kg",
        dimensione="0.350",
    )
    provider = ProviderFinto([_risposta(_scelta(1, "p1", confidenza=0.72))])

    riga = await _unica(fabbrica, provider, utente, CACAO)

    (inviata,) = _ingresso(provider)["righe"]
    (candidato,) = inviata["candidati"]
    assert candidato == {
        "id": "p1",
        "nome": "Frollini",
        "marca": "Mulino",
        "formato": {"quantita": "0.350", "unita_base": "kg"},
        # L'id corto del suo gruppo tra i gruppi dell'utente (ticket 12).
        "gruppo": "g1",
    }
    assert [g["nome"] for g in _ingresso(provider)["gruppi"]] == ["Frollini"]
    assert riga.passo is Passo.MODELLO_CANDIDATI
    assert riga.product_id == biscotti
    assert riga.group_id is not None
    assert riga.confidenza == Decimal("0.72")
    (alias,) = await _righe(
        fabbrica, "SELECT * FROM product_alias WHERE testo_grezzo = :t", t=CACAO
    )
    assert alias["product_id"] == biscotti
    assert alias["stato"] == "auto"
    assert alias["confidenza"] == Decimal("0.720")
    (abbinata,) = await _righe(
        fabbrica, "SELECT product_id FROM receipt_line WHERE testo_grezzo = :t", t=CACAO
    )
    assert abbinata["product_id"] == biscotti


async def _biscotti(fabbrica: Fabbrica, user_id: uuid.UUID) -> uuid.UUID:
    return await _prodotto(
        fabbrica, user_id, "Frollini", alias=[BISCOTTI_LIDL], unita_base="kg", dimensione="0.350"
    )


async def test_la_risposta_prodotto_nuovo_per_una_riga_di_zona_grigia_crea_un_prodotto(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    biscotti = await _biscotti(fabbrica, utente)
    provider = ProviderFinto([_risposta(_nuovo(1, "Frollini al cacao", unita_base="kg"))])

    riga = await _unica(fabbrica, provider, utente, CACAO)

    assert len(_ingresso(provider)["righe"][0]["candidati"]) == 1
    assert riga.passo is Passo.MODELLO_NUOVO
    assert riga.product_id not in (None, biscotti)
    (prodotto,) = await _righe(fabbrica, "SELECT * FROM product WHERE id = :id", id=riga.product_id)
    assert (prodotto["nome"], prodotto["stato"], prodotto["user_id"]) == (
        "Frollini al cacao",
        "auto",
        utente,
    )
    assert riga.candidati[0].product_id == biscotti


LATTE_PS = ("lidl", "LATTE PS UHT 1L", "latte parzialmente scremato uht 1l")
INTERO = "LATTE INTERO UHT 1L"


async def test_zona_grigia_e_righe_nuove_viaggiano_nella_stessa_chiamata(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    biscotti = await _biscotti(fabbrica, utente)
    await _prodotto(fabbrica, utente, "Latte", alias=[LATTE_PS], unita_base="L")
    receipt_id = await _scontrino(fabbrica, utente, [CACAO, INTERO, "PANE CASERECCIO"])
    provider = ProviderFinto(
        [
            _risposta(
                _scelta(1, "p1"),
                _nuovo(2, "Latte intero UHT", unita_base="L"),
                _nuovo(3, "Pane casereccio"),
            )
        ]
    )

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert len(provider.chiamate) == 1
    inviate = _ingresso(provider)["righe"]
    assert [r["testo_grezzo"] for r in inviate] == [CACAO, INTERO, "PANE CASERECCIO"]
    assert [r.passo for r in esito.righe] == [
        Passo.MODELLO_CANDIDATI,
        Passo.MODELLO_NUOVO,
        Passo.MODELLO_NUOVO,
    ]
    assert esito.righe[0].product_id == biscotti


async def test_la_riga_sotto_soglia_bassa_non_riceve_candidati_di_prodotto(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    latte = await _prodotto(fabbrica, utente, "Latte", alias=[LATTE_PS], unita_base="L")
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte intero UHT", unita_base="L"))])

    riga = await _unica(fabbrica, provider, utente, INTERO)

    (inviata,) = _ingresso(provider)["righe"]
    assert inviata["candidati"] == []
    assert str(latte) not in provider.chiamate[0].prompt
    # L'esito li registra comunque, per l'eval.
    assert riga.miglior_candidato == latte
    assert riga.passo is Passo.MODELLO_NUOVO


async def test_una_scelta_fuori_dai_candidati_lascia_la_riga_da_abbinare_e_abbina_le_altre(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _biscotti(fabbrica, utente)
    altro = await _utente(fabbrica)
    dell_altro = await _biscotti(fabbrica, altro)
    mio_non_candidato = await _prodotto(fabbrica, utente, "Detersivo piatti")
    receipt_id = await _scontrino(fabbrica, utente, [CACAO, "BISCOTTI FROLLINI CACAO 700G", INTERO])
    provider = ProviderFinto(
        [
            _risposta(
                _scelta(1, str(dell_altro)),
                _scelta(2, str(mio_non_candidato)),
                _nuovo(3, "Latte intero UHT", unita_base="L"),
            )
        ]
    )

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert [(r.passo, r.motivo) for r in esito.righe] == [
        (None, MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO),
        (None, MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO),
        (Passo.MODELLO_NUOVO, None),
    ]
    righe = {
        r["testo_grezzo"]: r["product_id"]
        for r in await _righe(fabbrica, "SELECT testo_grezzo, product_id FROM receipt_line")
    }
    assert righe[CACAO] is None
    assert righe["BISCOTTI FROLLINI CACAO 700G"] is None
    assert righe[INTERO] is not None
    (alias,) = await _righe(
        fabbrica, "SELECT count(*) AS n FROM product_alias WHERE user_id = :u", u=utente
    )
    # L'alias dei biscotti e quello del latte intero: nessuno per le righe non valide.
    assert alias["n"] == 2
