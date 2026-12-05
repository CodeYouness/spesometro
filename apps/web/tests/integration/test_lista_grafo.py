"""Grafo della lista con il checkpoint su Postgres (ticket 05 di `lista-ottimizzata`)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.postgres.base import BasePostgresSaver
from langgraph.types import Command
from spesometro_db.models import ShoppingList
from spesometro_web.lista.servizio import ListaNonDisponibile, ServizioLista, checkpointer_postgres
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from sqlalchemy import select

from apps.web.tests.integration.aiuti_lista import Fabbrica, acquisto, gruppo, prodotto, utente

OGGI = date(2026, 12, 3)


@pytest.fixture
async def checkpointer(fabbrica: Fabbrica, database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    # `fabbrica` migra il database: le tabelle del checkpoint le crea la migrazione 0006.
    async with checkpointer_postgres(database_url) as saver:
        yield saver


def _servizio(fabbrica: Fabbrica, checkpointer: BaseCheckpointSaver | None) -> ServizioLista:
    s = ServizioLista(session_factory=fabbrica, ricalcolo=ricalcola_magazzino_dopo)
    s.imposta_checkpointer(checkpointer)
    return s


async def _latte_da_comprare(fabbrica: Fabbrica) -> tuple[uuid.UUID, uuid.UUID]:
    """Utente con un latte comprato due volte in Coop, finito: entra in lista."""
    uid = await utente(fabbrica)
    gid = await gruppo(fabbrica, uid)
    pid = await prodotto(fabbrica, uid, gid)
    for giorno in (1, 11):
        await acquisto(fabbrica, uid, pid, date(2026, 11, giorno), quantita="2", prezzo="2.00")
    return uid, gid


async def test_proposta_modifica_approva(fabbrica: Fabbrica, checkpointer: AsyncPostgresSaver):
    uid, gid = await _latte_da_comprare(fabbrica)
    servizio = _servizio(fabbrica, checkpointer)
    proposta = await servizio.prepara(uid, OGGI)
    assert proposta["vuota"] is False
    (r,) = proposta["righe"]
    assert (r["group_id"], r["catena"], r["fonte"]) == (str(gid), "coop", "ultimo_pagato")

    # Nessuna scrittura prima dell'approvazione: la riga è ancora una proposta vuota.
    async with fabbrica() as session:
        lista = (await session.execute(select(ShoppingList))).scalar_one()
    assert (lista.stato, lista.righe) == ("proposta", None)

    # Un nuovo servizio (come dopo un deploy) ritrova la proposta dal checkpoint.
    altro = _servizio(fabbrica, checkpointer)
    lista_id, letta = await altro.proposta(uid)
    assert letta == proposta

    stato = await altro.rispondi(uid, lista_id, {"azione": "modifica", "quantita": {str(gid): "5"}})
    assert Decimal(stato["proposta"]["righe"][0]["quantita"]) == 5
    assert stato["proposta"]["righe"][0]["costo"] == "5.00"  # 1,00 €/L

    await altro.rispondi(uid, lista_id, {"azione": "approva"})
    approvata = await altro.approvata(uid)
    assert approvata is not None
    assert approvata.totale == Decimal("5.00")
    assert approvata.testo == "Coop:\n- latte 5 L"
    assert await altro.proposta(uid) is None
    # Chiusa la proposta, i suoi checkpoint non restano.
    assert await checkpointer.aget_tuple(altro._config(lista_id)) is None


async def test_approvare_una_proposta_sostituita_non_dice_approvata(
    fabbrica: Fabbrica, checkpointer: AsyncPostgresSaver
) -> None:
    # Revisione: Prepara in un'altra scheda scarta la proposta tra il controllo e l'UPDATE.
    uid, _ = await _latte_da_comprare(fabbrica)
    servizio = _servizio(fabbrica, checkpointer)
    await servizio.prepara(uid, OGGI)
    lista_id, _ = await servizio.proposta(uid)
    async with fabbrica() as session, session.begin():
        riga = await session.get(ShoppingList, lista_id)
        riga.stato = "scartata"
    grafo = servizio._grafo_pronto()

    stato = await grafo.ainvoke(Command(resume={"azione": "approva"}), servizio._config(lista_id))

    assert stato["esito"] == "non_salvata"
    assert await servizio.approvata(uid) is None


async def test_togli_e_scarta(fabbrica: Fabbrica, checkpointer: AsyncPostgresSaver) -> None:
    uid, gid = await _latte_da_comprare(fabbrica)
    servizio = _servizio(fabbrica, checkpointer)
    await servizio.prepara(uid, OGGI)
    lista_id, _ = await servizio.proposta(uid)
    stato = await servizio.rispondi(uid, lista_id, {"azione": "modifica", "tolte": [str(gid)]})
    assert stato["proposta"]["vuota"] is True
    # Una lista vuota non si approva: «approva» la scarta.
    await servizio.rispondi(uid, lista_id, {"azione": "approva"})
    assert await servizio.approvata(uid) is None
    async with fabbrica() as session:
        assert (await session.execute(select(ShoppingList.stato))).scalar_one() == "scartata"


async def test_nuova_proposta_scarta_la_precedente_e_utenti_separati(
    fabbrica: Fabbrica, checkpointer: AsyncPostgresSaver
) -> None:
    uid, _ = await _latte_da_comprare(fabbrica)
    altro_utente = await utente(fabbrica)
    servizio = _servizio(fabbrica, checkpointer)
    await servizio.prepara(uid, OGGI)
    prima, _ = await servizio.proposta(uid)
    await servizio.prepara(uid, OGGI)
    seconda, _ = await servizio.proposta(uid)
    assert prima != seconda
    with pytest.raises(ListaNonDisponibile):
        await servizio.rispondi(uid, prima, {"azione": "approva"})
    with pytest.raises(ListaNonDisponibile):
        await servizio.rispondi(altro_utente, seconda, {"azione": "approva"})
    assert await servizio.proposta(altro_utente) is None


async def test_senza_checkpointer_non_disponibile(fabbrica: Fabbrica) -> None:
    servizio = _servizio(fabbrica, None)
    with pytest.raises(ListaNonDisponibile):
        await servizio.prepara(uuid.uuid4(), OGGI)


def test_istruzioni_della_migrazione_come_la_libreria() -> None:
    """La migrazione 0006 congela le istruzioni del checkpointer: se la libreria cambia, si vede."""
    import importlib.util
    from pathlib import Path

    percorso = next(
        Path(__file__).resolve().parents[4].glob("packages/db/migrations/versions/0006_*.py")
    )
    spec = importlib.util.spec_from_file_location("migrazione_0006", percorso)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)

    def normale(s: str) -> str:
        return " ".join(s.replace("CONCURRENTLY ", "").split())

    assert [normale(s) for s in modulo.CHECKPOINT_MIGRATIONS] == [
        normale(s) for s in BasePostgresSaver.MIGRATIONS
    ]
