"""Collegamenti MCP nel database: rotazione, isolamento, pulizia (ADR 0038)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from spesometro_db import create_engine, create_session_factory
from spesometro_db.connettore import (
    CLIENT_ABBANDONATO,
    CLIENT_MAI_USATO,
    DURATA_ACCESSO,
    DURATA_RINNOVO,
    TOLLERANZA_ROTAZIONE,
    Collegamento,
    client_mcp,
    collegamenti_dell_utente,
    crea_collegamento,
    leggi_collegamento,
    pulisci_connettore,
    registra_client,
    ruota,
    scollega,
    segna_uso,
)
from spesometro_db.models import User
from sqlalchemy import delete

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente

ADESSO = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
SECONDO = timedelta(seconds=1)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def collegato(
    fabbrica: Fabbrica, user_id: uuid.UUID, client_id: str = "client"
) -> Collegamento:
    if await client_mcp(fabbrica, client_id) is None:
        await registra_client(
            fabbrica, client_id=client_id, nome="Claude", redirect_uris=["https://x.test/cb"]
        )
    nuovo = await crea_collegamento(
        fabbrica, user_id=user_id, client_id=client_id, risorsa="https://s.test/mcp", adesso=ADESSO
    )
    assert nuovo is not None
    return nuovo


async def test_il_rinnovo_avanza_e_la_risposta_persa_si_ripete(fabbrica: Fabbrica) -> None:
    c = await collegato(fabbrica, await utente(fabbrica))
    primo = await ruota(fabbrica, collegamento_id=c.id, generazione=1, adesso=ADESSO + SECONDO)
    ripetuto = await ruota(
        fabbrica, collegamento_id=c.id, generazione=1, adesso=ADESSO + 30 * SECONDO
    )
    assert primo is not None and ripetuto is not None
    assert (primo.generazione, ripetuto.generazione) == (2, 2)
    assert ripetuto.ruotato_il == primo.ruotato_il


async def test_un_rinnovo_vecchio_elimina_il_collegamento(fabbrica: Fabbrica) -> None:
    c = await collegato(fabbrica, await utente(fabbrica))
    await ruota(fabbrica, collegamento_id=c.id, generazione=1, adesso=ADESSO)
    tardi = ADESSO + TOLLERANZA_ROTAZIONE + SECONDO
    assert await ruota(fabbrica, collegamento_id=c.id, generazione=1, adesso=tardi) is None
    assert await leggi_collegamento(fabbrica, c.id) is None


async def test_un_rinnovo_scaduto_non_vale(fabbrica: Fabbrica) -> None:
    c = await collegato(fabbrica, await utente(fabbrica))
    fine = ADESSO + DURATA_RINNOVO
    assert await ruota(fabbrica, collegamento_id=c.id, generazione=1, adesso=fine) is None


async def test_accesso_valido_un_ora_e_la_generazione_prima_solo_un_minuto(
    fabbrica: Fabbrica,
) -> None:
    c = await collegato(fabbrica, await utente(fabbrica))
    assert c.accesso_valido(1, ADESSO + DURATA_ACCESSO - SECONDO)
    assert not c.accesso_valido(1, ADESSO + DURATA_ACCESSO)
    c = await ruota(fabbrica, collegamento_id=c.id, generazione=1, adesso=ADESSO)
    assert c is not None
    assert c.accesso_valido(1, ADESSO + TOLLERANZA_ROTAZIONE)
    assert not c.accesso_valido(1, ADESSO + TOLLERANZA_ROTAZIONE + SECONDO)
    assert not c.accesso_valido(3, ADESSO)


async def test_ognuno_vede_e_scollega_solo_i_suoi(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    mio, suo = await collegato(fabbrica, io), await collegato(fabbrica, altro)
    assert [c.id for c in await collegamenti_dell_utente(fabbrica, user_id=io)] == [mio.id]
    assert not await scollega(fabbrica, user_id=io, collegamento_id=suo.id)
    assert await scollega(fabbrica, user_id=io, collegamento_id=mio.id)
    assert await leggi_collegamento(fabbrica, mio.id) is None
    assert await leggi_collegamento(fabbrica, suo.id) is not None


async def test_un_nuovo_consenso_dello_stesso_client_sostituisce(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    await collegato(fabbrica, io)
    nuovo = await collegato(fabbrica, io)
    assert [c.id for c in await collegamenti_dell_utente(fabbrica, user_id=io)] == [nuovo.id]


async def test_utente_eliminato_collegamenti_eliminati(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    c = await collegato(fabbrica, io)
    async with fabbrica() as session, session.begin():
        await session.execute(delete(User).where(User.id == io))
    assert await leggi_collegamento(fabbrica, c.id) is None


async def test_uso_contato(fabbrica: Fabbrica) -> None:
    c = await collegato(fabbrica, await utente(fabbrica))
    await segna_uso(fabbrica, c.id, adesso=ADESSO)
    await segna_uso(fabbrica, c.id, adesso=ADESSO + SECONDO)
    letto = await leggi_collegamento(fabbrica, c.id)
    assert letto is not None
    assert (letto.chiamate, letto.ultimo_uso_il) == (2, ADESSO + SECONDO)


async def test_un_client_usato_fino_a_ieri_non_e_abbandonato(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    c = await collegato(fabbrica, io)
    generazione, ieri = 1, ADESSO
    for _ in range(4):  # 200 giorni di uso, un rinnovo ogni 50
        ieri += timedelta(days=50)
        c2 = await ruota(fabbrica, collegamento_id=c.id, generazione=generazione, adesso=ieri)
        assert c2 is not None
        generazione = c2.generazione
    await scollega(fabbrica, user_id=io, collegamento_id=c.id)
    await pulisci_connettore(fabbrica, adesso=ieri + timedelta(days=1))
    assert await client_mcp(fabbrica, "client") is not None


async def test_pulizia(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    vivo = await collegato(fabbrica, io, "vivo")
    lasciato = await collegato(fabbrica, io, "lasciato")
    await scollega(fabbrica, user_id=io, collegamento_id=lasciato.id)
    await registra_client(fabbrica, client_id="mai", nome="x", redirect_uris=["https://x.test"])
    reale = datetime.now(UTC)

    await pulisci_connettore(fabbrica, adesso=min(reale, ADESSO) + timedelta(days=1))
    assert await client_mcp(fabbrica, "mai") is not None

    await pulisci_connettore(
        fabbrica, adesso=max(reale, ADESSO) + CLIENT_MAI_USATO + timedelta(days=1)
    )
    assert await client_mcp(fabbrica, "mai") is None
    assert await client_mcp(fabbrica, "lasciato") is not None
    assert await leggi_collegamento(fabbrica, vivo.id) is not None

    await pulisci_connettore(fabbrica, adesso=ADESSO + CLIENT_ABBANDONATO + timedelta(days=1))
    assert await client_mcp(fabbrica, "lasciato") is None
    assert await leggi_collegamento(fabbrica, vivo.id) is None
