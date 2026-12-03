"""Decisioni superate dalla revisione mentre il modello risponde (revisione della feature).

Le decisioni del matching si leggono prima della chiamata al modello, che può durare minuti; nel
frattempo l'utente può rifiutare un abbinamento dalla coda di revisione. La scrittura rilegge
alias e rifiuti dopo il lock sul `Receipt` e non applica una decisione non più valida: nel
dubbio la riga resta da abbinare. Il `Provider` finto esegue il rifiuto quando viene chiamato,
prima di rispondere: il test è deterministico. Righe sintetiche (ADR 0011).
"""

import itertools
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.decisione_matching import Passo
from spesometro_core.matching_modello import MotivoRigaNonValida
from spesometro_core.provider.base import RispostaProvider, Turno
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, abbina_scontrino
from spesometro_db.models import Receipt, ReceiptLine
from spesometro_db.revisione import rifiuta_abbinamento
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

_MINUTI = itertools.count()


class ProviderCheAspetta(ProviderFinto):
    """Prima di rispondere esegue `mentre_risponde`: ciò che l'utente fa durante la chiamata."""

    def __init__(
        self,
        risposte: Sequence[RispostaProvider | Exception],
        mentre_risponde: Callable[[], Awaitable[None]],
    ) -> None:
        super().__init__(risposte)
        self._mentre_risponde = mentre_risponde

    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        await self._mentre_risponde()
        return await super().genera(immagini, prompt, schema, turni_precedenti)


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


async def _scontrino(fabbrica: Fabbrica, user_id: uuid.UUID, righe: list[str]) -> uuid.UUID:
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
                    "quantita": Decimal(1),
                    "prezzo": Decimal("1.00"),
                    "fonte": Fonte.SCONTRINO.value,
                    "fonte_id": receipt_id,
                }
                for testo in righe
            ],
        )
    return receipt_id


def _nuovo(riga: int, nome: str, *, unita_base: str) -> dict[str, Any]:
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
        "confidenza": 0.9,
    }


def _risposta(*righe: dict[str, Any]) -> RispostaProvider:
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


def _rifiuto(fabbrica: Fabbrica, user_id: uuid.UUID, testo: str) -> Callable[[], Awaitable[None]]:
    """Il rifiuto dalla coda dell'abbinamento `auto` di `testo`, nella sua transazione."""

    async def rifiuta() -> None:
        (alias,) = await _righe(
            fabbrica,
            "SELECT id FROM product_alias WHERE testo_grezzo = :t AND stato = 'auto'",
            t=testo,
        )
        async with fabbrica() as session, session.begin():
            assert await rifiuta_abbinamento(session, user_id=user_id, alias_id=alias["id"])

    return rifiuta


async def _primo(fabbrica: Fabbrica, utente: uuid.UUID, testo: str, unita_base: str) -> uuid.UUID:
    """Uno scontrino con `testo`, abbinato dal modello: nasce l'alias `auto` testo → prodotto."""
    receipt_id = await _scontrino(fabbrica, utente, [testo])
    provider = ProviderFinto([_risposta(_nuovo(1, "Prodotto", unita_base=unita_base))])
    (riga,) = (await _abbina(fabbrica, provider, utente, receipt_id)).righe
    assert riga.product_id is not None
    return riga.product_id


async def _della_riga(fabbrica: Fabbrica, receipt_id: uuid.UUID, testo: str) -> Any:
    (riga,) = await _righe(
        fabbrica,
        "SELECT product_id FROM receipt_line WHERE receipt_id = :r AND testo_grezzo = :t",
        r=receipt_id,
        t=testo,
    )
    return riga["product_id"]


async def test_un_alias_rifiutato_mentre_il_modello_risponde_non_abbina_la_riga(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    latte = "LATTE PS UHT 1L"
    await _primo(fabbrica, utente, latte, "L")
    secondo = await _scontrino(fabbrica, utente, [latte, "PANE COMUNE"])
    # Il latte va all'alias (letto prima); il pane va al modello, che intanto vede il rifiuto.
    provider = ProviderCheAspetta(
        [_risposta(_nuovo(1, "Pane", unita_base="pezzo"))], _rifiuto(fabbrica, utente, latte)
    )

    esito = await _abbina(fabbrica, provider, utente, secondo)

    per_testo = dict(zip([latte, "PANE COMUNE"], esito.righe, strict=True))
    assert (per_testo[latte].passo, per_testo[latte].motivo) == (
        None,
        MotivoRigaNonValida.DECISIONE_SUPERATA,
    )
    assert await _della_riga(fabbrica, secondo, latte) is None
    assert per_testo["PANE COMUNE"].passo is Passo.MODELLO_NUOVO
    # Nessun alias non rifiutato per il latte.
    alias = await _righe(
        fabbrica, "SELECT stato FROM product_alias WHERE testo_grezzo = :t", t=latte
    )
    assert [a["stato"] for a in alias] == ["rifiutato"]


async def test_un_prodotto_rifiutato_mentre_il_modello_risponde_non_si_abbina_per_trigrammi(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Testo grezzo diverso, stesso testo normalizzato («YOG» → «yogurt»): somiglianza 1.
    yogurt = "YOGURT BIANCO 2X125G"
    prodotto = await _primo(fabbrica, utente, yogurt, "kg")
    secondo = await _scontrino(fabbrica, utente, ["YOG BIANCO 2X125G", "PANE COMUNE"])
    provider = ProviderCheAspetta(
        [_risposta(_nuovo(1, "Pane", unita_base="pezzo"))], _rifiuto(fabbrica, utente, yogurt)
    )

    esito = await _abbina(fabbrica, provider, utente, secondo)

    per_testo = dict(zip(["PANE COMUNE", "YOG BIANCO 2X125G"], esito.righe, strict=True))
    riga = per_testo["YOG BIANCO 2X125G"]
    assert riga.candidati[0].product_id == prodotto
    assert (riga.passo, riga.motivo) == (None, MotivoRigaNonValida.DECISIONE_SUPERATA)
    assert await _della_riga(fabbrica, secondo, "YOG BIANCO 2X125G") is None
    nuovi = await _righe(
        fabbrica,
        "SELECT * FROM product_alias WHERE testo_grezzo = 'YOG BIANCO 2X125G'",
    )
    assert nuovi == []
