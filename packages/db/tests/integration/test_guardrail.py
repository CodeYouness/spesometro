"""Consumo letto dai `Job` e dai messaggi della chat per i guardrail (spec guardrail S4, ticket
02, ADR 0030; chat ticket 07, ADR 0031).

Postgres usa e getta, un database nuovo per test: la spesa globale è quella dei `Job` scritti
qui. Due utenti; i `Job` hanno `creato_il` esplicito, attorno alla mezzanotte italiana.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core.guardrail import Consumo
from spesometro_db import create_engine, create_session_factory
from spesometro_db.chat import apri_conversazione
from spesometro_db.guardrail import consumo
from spesometro_db.models import ChatMessage, Job
from sqlalchemy import insert

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente

D = Decimal
# 7/12 d'inverno: la mezzanotte italiana è alle 23:00 UTC del giorno prima.
ADESSO = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
MEZZANOTTE = datetime(2026, 12, 6, 23, 0, tzinfo=UTC)
UN_SECONDO = timedelta(seconds=1)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _job(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    creato_il: datetime,
    *,
    tipo: str = "estrazione_scontrino",
    costo: Any = None,
    risultato: dict[str, Any] | None = None,
) -> None:
    if risultato is None and costo is not None:
        risultato = {"costo_usd": costo}
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Job).values(
                user_id=user_id, tipo=tipo, payload={}, risultato=risultato, creato_il=creato_il
            )
        )


async def _messaggio(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    creato_il: datetime,
    *,
    ruolo: str = "assistente",
    costo: str | None = None,
) -> None:
    async with fabbrica() as session, session.begin():
        conversation_id = await apri_conversazione(session, user_id=user_id)
        await session.execute(
            insert(ChatMessage).values(
                user_id=user_id,
                conversation_id=conversation_id,
                ruolo=ruolo,
                testo="testo sintetico",
                costo_usd=None if costo is None else D(costo),
                creato_il=creato_il,
            )
        )


async def _domanda_e_risposta(
    fabbrica: Fabbrica, user_id: uuid.UUID, creato_il: datetime, costo: str
) -> None:
    await _messaggio(fabbrica, user_id, creato_il, ruolo="utente")
    await _messaggio(fabbrica, user_id, creato_il + UN_SECONDO, costo=costo)


async def _consumo(fabbrica: Fabbrica, user_id: uuid.UUID, adesso: datetime = ADESSO) -> Consumo:
    async with fabbrica() as session:
        return await consumo(session, user_id=user_id, adesso=adesso)


async def test_senza_job_il_consumo_e_zero(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)

    assert await _consumo(fabbrica, io) == Consumo(D(0), D(0), 0, 0, None, 0)


async def test_la_spesa_del_giorno_parte_dalla_mezzanotte_italiana(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _job(fabbrica, io, MEZZANOTTE - UN_SECONDO, costo="0.30")  # ieri in Italia
    await _job(fabbrica, io, MEZZANOTTE, costo="0.10")
    await _job(fabbrica, io, ADESSO - UN_SECONDO, costo="0.0125")

    letto = await _consumo(fabbrica, io)

    assert letto.spesa_utente == D("0.1125")
    assert letto.job_quota_oggi == 2


async def test_alle_23_30_utc_il_giorno_italiano_e_gia_il_successivo(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _job(fabbrica, io, datetime(2026, 12, 7, 22, 59, tzinfo=UTC), costo="0.40")
    await _job(fabbrica, io, datetime(2026, 12, 7, 23, 10, tzinfo=UTC), costo="0.05")

    letto = await _consumo(fabbrica, io, datetime(2026, 12, 7, 23, 30, tzinfo=UTC))

    assert letto.spesa_utente == D("0.05")


async def test_al_cambio_all_ora_legale_la_mezzanotte_e_alle_23_utc_e_finisce_alle_22(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    # 29/3/2026: in Italia dalle 23:00 UTC del 28 alle 22:00 UTC del 29 (23 ore).
    await _job(fabbrica, io, datetime(2026, 3, 28, 22, 59, tzinfo=UTC), costo="1")
    await _job(fabbrica, io, datetime(2026, 3, 28, 23, 0, tzinfo=UTC), costo="0.20")
    await _job(fabbrica, io, datetime(2026, 3, 29, 21, 59, tzinfo=UTC), costo="0.03")
    await _job(fabbrica, io, datetime(2026, 3, 29, 22, 0, tzinfo=UTC), costo="1")

    letto = await _consumo(fabbrica, io, datetime(2026, 3, 29, 21, 59, 30, tzinfo=UTC))

    assert letto.spesa_utente == D("0.23")


async def test_al_ritorno_all_ora_solare_il_giorno_dura_25_ore(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    # 25/10/2026: in Italia dalle 22:00 UTC del 24 alle 23:00 UTC del 25.
    await _job(fabbrica, io, datetime(2026, 10, 24, 21, 59, tzinfo=UTC), costo="1")
    await _job(fabbrica, io, datetime(2026, 10, 24, 22, 0, tzinfo=UTC), costo="0.20")
    await _job(fabbrica, io, datetime(2026, 10, 25, 22, 59, tzinfo=UTC), costo="0.03")

    letto = await _consumo(fabbrica, io, datetime(2026, 10, 25, 22, 59, 30, tzinfo=UTC))

    assert letto.spesa_utente == D("0.23")


@pytest.mark.parametrize(
    "risultato",
    [
        None,
        {},
        {"costo_usd": None},
        {"costo_usd": "n/d"},
        {"costo_usd": ""},
        {"costo_usd": {"usd": 1}},
        {"altro": "0.5"},
    ],
)
async def test_un_costo_mancante_o_non_numerico_conta_zero(
    fabbrica: Fabbrica, risultato: dict[str, Any] | None
) -> None:
    io = await utente(fabbrica)
    await _job(fabbrica, io, ADESSO, risultato=risultato)
    await _job(fabbrica, io, ADESSO, costo="0.01")

    letto = await _consumo(fabbrica, io)

    assert letto.spesa_utente == D("0.01")
    assert letto.job_quota_oggi == 2


@pytest.mark.parametrize(("costo", "atteso"), [("1E-7", "0.0000001"), (0.25, "0.25"), ("3", "3")])
async def test_i_costi_in_notazione_scientifica_o_numeri_json_contano(
    fabbrica: Fabbrica, costo: Any, atteso: str
) -> None:
    io = await utente(fabbrica)
    await _job(fabbrica, io, ADESSO, costo=costo)

    assert (await _consumo(fabbrica, io)).spesa_utente == D(atteso)


async def test_la_spesa_globale_somma_tutti_gli_utenti_quella_dell_utente_solo_la_sua(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    await _job(fabbrica, io, ADESSO, costo="0.20")
    await _job(fabbrica, altro, ADESSO, costo="1.30")
    await _job(fabbrica, altro, MEZZANOTTE - UN_SECONDO, costo="5")

    mio, suo = await _consumo(fabbrica, io), await _consumo(fabbrica, altro)

    assert (mio.spesa_utente, mio.spesa_globale) == (D("0.20"), D("1.50"))
    assert (suo.spesa_utente, suo.spesa_globale) == (D("1.30"), D("1.50"))


async def test_la_quota_di_oggi_conta_solo_scontrini_preparazioni_e_pagine(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    for tipo in (
        "estrazione_scontrino",
        "matching_scontrino",
        "preparazione_volantino",
        "estrazione_pagina_volantino",
        "matching_volantino",
        "matching_offerte_valide",
        "embedding_offerte",
    ):
        await _job(fabbrica, io, ADESSO, tipo=tipo)
    await _job(fabbrica, io, ADESSO, tipo="ricalcolo_magazzino", costo="0.10")
    await _job(fabbrica, io, MEZZANOTTE - UN_SECONDO, tipo="matching_scontrino")
    await _job(fabbrica, altro, ADESSO, tipo="matching_scontrino")

    letto = await _consumo(fabbrica, io)

    assert letto.job_quota_oggi == 3
    # Il costo conta comunque, qualunque sia il tipo.
    assert letto.spesa_utente == D("0.10")


async def test_i_caricamenti_sono_quelli_degli_ultimi_60_minuti_col_piu_vecchio(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    await _job(fabbrica, io, ADESSO - timedelta(minutes=60))  # appena fuori
    await _job(fabbrica, io, ADESSO - timedelta(minutes=59), tipo="preparazione_volantino")
    await _job(fabbrica, io, ADESSO - timedelta(minutes=5))
    await _job(fabbrica, io, ADESSO - timedelta(minutes=1), tipo="matching_scontrino")
    await _job(fabbrica, io, ADESSO - timedelta(minutes=1), tipo="estrazione_pagina_volantino")
    await _job(fabbrica, altro, ADESSO - timedelta(minutes=1))

    letto = await _consumo(fabbrica, io)

    assert letto.caricamenti_ultima_ora == 2
    assert letto.primo_caricamento == ADESSO - timedelta(minutes=59)


async def test_la_finestra_dei_caricamenti_attraversa_la_mezzanotte(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _job(fabbrica, io, MEZZANOTTE - timedelta(minutes=20))
    await _job(fabbrica, io, MEZZANOTTE + timedelta(minutes=10))

    letto = await _consumo(fabbrica, io, MEZZANOTTE + timedelta(minutes=30))

    assert letto.caricamenti_ultima_ora == 2
    assert letto.job_quota_oggi == 1


# --- Messaggi della chat (ticket 07): spesa e domande del giorno ------------------------------


async def test_la_spesa_somma_job_e_messaggi_della_chat(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _job(fabbrica, io, ADESSO, costo="0.20")
    await _domanda_e_risposta(fabbrica, io, ADESSO, "0.0125")
    await _domanda_e_risposta(fabbrica, io, ADESSO + UN_SECONDO * 5, "0.03")

    letto = await _consumo(fabbrica, io)

    assert letto.spesa_utente == D("0.2425")
    assert letto.spesa_globale == D("0.2425")
    assert letto.domande_oggi == 2
    # Le domande non sono `Job` né caricamenti.
    assert (letto.job_quota_oggi, letto.caricamenti_ultima_ora) == (1, 1)


async def test_la_spesa_dei_soli_messaggi_conta(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _domanda_e_risposta(fabbrica, io, ADESSO, "0.50")

    letto = await _consumo(fabbrica, io)

    assert (letto.spesa_utente, letto.spesa_globale) == (D("0.50"), D("0.50"))
    assert letto.job_quota_oggi == 0


async def test_i_messaggi_contano_dalla_mezzanotte_italiana(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _messaggio(fabbrica, io, MEZZANOTTE - UN_SECONDO, ruolo="utente")  # ieri in Italia
    await _messaggio(fabbrica, io, MEZZANOTTE - UN_SECONDO, costo="0.40")
    await _messaggio(fabbrica, io, MEZZANOTTE, ruolo="utente")
    await _messaggio(fabbrica, io, MEZZANOTTE, costo="0.07")
    # Domani in Italia (dopo le 23:00 UTC del 7/12): fuori.
    await _messaggio(fabbrica, io, datetime(2026, 12, 7, 23, 0, tzinfo=UTC), costo="1")

    letto = await _consumo(fabbrica, io)

    assert letto.spesa_utente == D("0.07")
    assert letto.domande_oggi == 1


async def test_un_messaggio_senza_costo_conta_zero(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await _messaggio(fabbrica, io, ADESSO, ruolo="utente")
    await _messaggio(fabbrica, io, ADESSO + UN_SECONDO)  # errore senza chiamate: costo nullo

    letto = await _consumo(fabbrica, io)

    assert letto.spesa_utente == D(0)
    assert letto.domande_oggi == 1


async def test_messaggi_dell_utente_e_di_tutti(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    await _domanda_e_risposta(fabbrica, io, ADESSO, "0.10")
    await _domanda_e_risposta(fabbrica, altro, ADESSO, "0.25")
    await _domanda_e_risposta(fabbrica, altro, ADESSO + UN_SECONDO * 5, "0.05")
    await _job(fabbrica, altro, ADESSO, costo="1")

    mio, suo = await _consumo(fabbrica, io), await _consumo(fabbrica, altro)

    assert (mio.spesa_utente, mio.spesa_globale, mio.domande_oggi) == (D("0.10"), D("1.40"), 1)
    assert (suo.spesa_utente, suo.spesa_globale, suo.domande_oggi) == (D("1.30"), D("1.40"), 2)
