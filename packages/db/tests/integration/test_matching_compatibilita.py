"""Compatibilità tra la riga e il prodotto già in catalogo (revisione della feature).

Il prezzo unitario di `price_observation` divide per la quantità (prodotto a peso variabile) o
per quantità × `dimensione_base` (gli altri): una riga a peso abbinata a una confezione, o una
riga da 0,5 l abbinata al prodotto da 1 l, dà un prezzo unitario sbagliato. Nel dubbio la riga
resta da abbinare o va al modello. Il catalogo è scritto direttamente; righe sintetiche
(ADR 0011).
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
from spesometro_db.matching import EsitoRigaMatching, abbina_scontrino
from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_db.revisione import CampoNonValido, cambia_prodotto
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


async def _prodotto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    nome: str,
    *,
    unita_di_vendita: str,
    unita_base: str,
    dimensione: str | None,
    alias: Sequence[tuple[str, str]] = (),
) -> uuid.UUID:
    """Un `Product` `auto` col suo gruppo e gli alias Lidl `auto` (testo grezzo, normalizzato).

    Senza alias ha un alias `rivisto` di un'altra catena e di un testo suo: un prodotto `auto`
    senza righe né alias non rifiutati non è candidato per nome (`catalogo.prodotto_in_uso`)."""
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
                group_id=group_id,
                unita_di_vendita=unita_di_vendita,
                unita_base=unita_base,
                dimensione_base=None if dimensione is None else Decimal(dimensione),
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
        )
        in_uso = [("lidl", g, n) for g, n in alias] or [
            ("altra", f"IN USO {product_id}", f"in uso {product_id}")
        ]
        for catena, grezzo, normalizzato in in_uso:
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
    fabbrica: Fabbrica, user_id: uuid.UUID, righe: list[tuple[str, str]]
) -> uuid.UUID:
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena="lidl",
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
                    "quantita": Decimal(quantita),
                    "prezzo": Decimal("1.00"),
                    "fonte": Fonte.SCONTRINO.value,
                    "fonte_id": receipt_id,
                }
                for testo, quantita in righe
            ],
        )
    return receipt_id


def _nuovo(riga: int, nome: str, *, unita_di_vendita: str, unita_base: str) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": unita_di_vendita,
            "dimensione": None,
            "unita_base": unita_base,
            "categoria": "altro",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "durata_stimata"},
        },
        "confidenza": 0.8,
    }


def _scelta(riga: int, prodotto_id: str) -> dict[str, Any]:
    return {"riga": riga, "prodotto_id": prodotto_id, "prodotto_nuovo": None, "confidenza": 0.7}


def _risposta(*righe: dict[str, Any]) -> Any:
    return risposta_finta({"righe": list(righe)})


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _unica(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, testo: str, quantita: str
) -> EsitoRigaMatching:
    receipt_id = await _scontrino(fabbrica, user_id, [(testo, quantita)])
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    (riga,) = esito.righe
    return riga


def _candidati_nel_prompt(provider: ProviderFinto) -> list[Any]:
    (chiamata,) = provider.chiamate
    dati = json.loads(chiamata.prompt.split("DATI:\n", 1)[1])
    (riga,) = dati["righe"]
    return riga["candidati"]


async def _prodotto_della_riga(fabbrica: Fabbrica, testo: str) -> Any:
    (riga,) = await _righe(
        fabbrica, "SELECT product_id FROM receipt_line WHERE testo_grezzo = :t", t=testo
    )
    return riga["product_id"]


async def test_una_riga_a_peso_non_va_all_alias_di_una_confezione(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _prodotto(
        fabbrica,
        utente,
        "Mele golden",
        unita_di_vendita="pezzo",
        unita_base="kg",
        dimensione="0.5",
        alias=[("MELE GOLDEN", "mele golden")],
    )
    provider = ProviderFinto([])

    riga = await _unica(fabbrica, provider, utente, "MELE GOLDEN", "0.850")

    assert provider.chiamate == []
    assert (riga.passo, riga.motivo) == (None, MotivoRigaNonValida.PRODOTTO_INCOMPATIBILE)
    assert await _prodotto_della_riga(fabbrica, "MELE GOLDEN") is None


async def test_una_riga_con_formato_non_va_all_alias_di_un_prodotto_a_peso(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _prodotto(
        fabbrica,
        utente,
        "Pomodorini",
        unita_di_vendita="peso_variabile",
        unita_base="kg",
        dimensione=None,
        alias=[("POMODORINI 500G", "pomodorini 500g")],
    )

    riga = await _unica(fabbrica, ProviderFinto([]), utente, "POMODORINI 500G", "1")

    assert (riga.passo, riga.motivo) == (None, MotivoRigaNonValida.PRODOTTO_INCOMPATIBILE)


async def test_una_riga_a_quantita_intera_senza_formato_va_all_alias_di_un_prodotto_a_peso(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # ADR 0021 punto 9: con quantità intera lo dice il prodotto.
    banane = await _prodotto(
        fabbrica,
        utente,
        "Banane",
        unita_di_vendita="peso_variabile",
        unita_base="kg",
        dimensione=None,
        alias=[("BANANE", "banane")],
    )

    riga = await _unica(fabbrica, ProviderFinto([]), utente, "BANANE", "1")

    assert (riga.passo, riga.product_id) == (Passo.ALIAS, banane)


async def test_una_riga_a_peso_simile_a_una_confezione_non_ha_candidati_e_la_scelta_non_vale(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    confezione = await _prodotto(
        fabbrica, utente, "mele golden", unita_di_vendita="pezzo", unita_base="kg", dimensione="0.5"
    )
    # Il modello prova a scegliere un candidato: non ne ha ricevuti.
    provider = ProviderFinto([_risposta(_scelta(1, "p1"))])

    riga = await _unica(fabbrica, provider, utente, "MELE GOLDEN", "0.850")

    assert riga.candidati[0].product_id == confezione  # sopra la soglia alta
    assert _candidati_nel_prompt(provider) == []
    assert (riga.passo, riga.motivo) == (None, MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO)
    assert await _prodotto_della_riga(fabbrica, "MELE GOLDEN") is None


async def test_un_formato_diverso_sopra_soglia_alta_va_al_modello_tra_i_candidati(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    un_litro = await _prodotto(
        fabbrica,
        utente,
        "Latte",
        unita_di_vendita="pezzo",
        unita_base="L",
        dimensione="1",
        alias=[
            (
                "LATTE PS UHT ALTA DIGERIBILITA 1L",
                "latte parzialmente scremato uht alta digeribilita 1l",
            )
        ],
    )
    provider = ProviderFinto(
        [_risposta(_nuovo(1, "Latte PS", unita_di_vendita="pezzo", unita_base="L"))]
    )

    # Somiglianza 0,857 col testo dell'alias: solo il formato è diverso.
    riga = await _unica(fabbrica, provider, utente, "LATTE PS UHT ALTA DIGERIBILITA 0,5L", "1")

    assert riga.candidati[0].product_id == un_litro
    assert riga.candidati[0].somiglianza >= Decimal("0.85")
    assert [c["id"] for c in _candidati_nel_prompt(provider)] == ["p1"]
    assert riga.passo is Passo.MODELLO_NUOVO
    assert riga.product_id != un_litro


async def test_lo_stesso_formato_sopra_soglia_alta_si_abbina_senza_modello(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    mezzo_litro = await _prodotto(
        fabbrica,
        utente,
        "Latte",
        unita_di_vendita="pezzo",
        unita_base="L",
        dimensione="0.500",
        alias=[("LATTE P.S. UHT 0,5L", "latte parzialmente scremato uht 0,5l")],
    )
    provider = ProviderFinto([])

    riga = await _unica(fabbrica, provider, utente, "LATTE PS UHT 0,5L", "1")

    assert provider.chiamate == []
    assert (riga.passo, riga.product_id) == (Passo.TRIGRAMMI, mezzo_litro)


async def test_cambia_prodotto_rifiuta_un_prodotto_incompatibile_con_le_righe(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    banane = await _prodotto(
        fabbrica,
        utente,
        "Banane",
        unita_di_vendita="peso_variabile",
        unita_base="kg",
        dimensione=None,
        alias=[("BANANE", "banane")],
    )
    confezione = await _prodotto(
        fabbrica, utente, "Banane bio", unita_di_vendita="pezzo", unita_base="kg", dimensione="1"
    )
    await _unica(fabbrica, ProviderFinto([]), utente, "BANANE", "1.250")
    (alias,) = await _righe(fabbrica, "SELECT id FROM product_alias WHERE testo_grezzo = 'BANANE'")

    async with fabbrica() as session, session.begin():
        esito = await cambia_prodotto(
            session, user_id=utente, alias_id=alias["id"], product_id=confezione
        )

    assert isinstance(esito, CampoNonValido)
    # Nulla scritto: l'alias resta `auto` e la riga al suo prodotto.
    (dopo,) = await _righe(
        fabbrica, "SELECT stato FROM product_alias WHERE id = :id", id=alias["id"]
    )
    assert dopo["stato"] == "auto"
    assert await _prodotto_della_riga(fabbrica, "BANANE") == banane
    assert len(await _righe(fabbrica, "SELECT id FROM product_alias WHERE catena = 'lidl'")) == 1
