"""Il grafo della lista per le pagine: avvio, lettura della proposta aperta, risposte.

Il checkpointer si imposta nel `lifespan` dell'app (`AsyncPostgresSaver` vuole un event loop
attivo e il pool si apre lì); i test ne passano uno in memoria. Senza checkpointer la pagina
dice «non disponibile».
"""

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from spesometro_core import TipoFeedback
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.lista import ListaApprovata, nuova_proposta, proposta_aperta, ultima_approvata
from spesometro_db.magazzino import non_lo_compro_piu, segna_feedback

from spesometro_web.lista.grafo import Ricalcolo, costruisci_grafo

log = logging.getLogger(__name__)


class ListaNonDisponibile(Exception):
    """Il grafo non ha un checkpointer (avvio non finito) o la proposta non c'è più."""


class ServizioLista:
    def __init__(self, *, session_factory: FabbricaSessioni, ricalcolo: Ricalcolo) -> None:
        self._session_factory = session_factory
        self._ricalcolo = ricalcolo
        self._grafo: CompiledStateGraph | None = None
        self._checkpointer: BaseCheckpointSaver | None = None

    def imposta_checkpointer(self, checkpointer: BaseCheckpointSaver | None) -> None:
        self._checkpointer = checkpointer
        self._grafo = (
            None
            if checkpointer is None
            else costruisci_grafo(
                session_factory=self._session_factory,
                ricalcolo=self._ricalcolo,
                checkpointer=checkpointer,
            )
        )

    @property
    def disponibile(self) -> bool:
        return self._grafo is not None

    def _grafo_pronto(self) -> CompiledStateGraph:
        if self._grafo is None:
            raise ListaNonDisponibile
        return self._grafo

    @staticmethod
    def _config(lista_id: uuid.UUID) -> dict[str, Any]:
        return {"configurable": {"thread_id": str(lista_id)}}

    async def prepara(self, user_id: uuid.UUID, oggi: date) -> dict[str, Any]:
        """Una proposta nuova (quella aperta passa a scartata), fino all'approvazione."""
        grafo = self._grafo_pronto()
        precedente = await proposta_aperta(self._session_factory, user_id=user_id)
        lista_id = await nuova_proposta(self._session_factory, user_id=user_id)
        if precedente is not None:
            await self._dimentica(precedente)
        stato = await grafo.ainvoke(
            {"user_id": str(user_id), "oggi": oggi.isoformat(), "lista_id": str(lista_id)},
            self._config(lista_id),
        )
        return stato["proposta"]

    async def proposta(self, user_id: uuid.UUID) -> tuple[uuid.UUID, dict[str, Any]] | None:
        """La proposta aperta dell'utente in attesa di approvazione, se c'è."""
        grafo = self._grafo_pronto()
        lista_id = await proposta_aperta(self._session_factory, user_id=user_id)
        if lista_id is None:
            return None
        stato = await grafo.aget_state(self._config(lista_id))
        if "approvazione" not in stato.next or "proposta" not in stato.values:
            return None
        return lista_id, stato.values["proposta"]

    async def rispondi(
        self, user_id: uuid.UUID, lista_id: uuid.UUID, risposta: dict[str, Any]
    ) -> dict[str, Any]:
        """Riprende il grafo della proposta aperta dell'utente con `risposta` (`modifica`,
        `approva`, `scarta`). Lo stato dopo la ripresa: con `modifica` la proposta nuova."""
        grafo = self._grafo_pronto()
        if await proposta_aperta(self._session_factory, user_id=user_id) != lista_id:
            raise ListaNonDisponibile
        stato = await grafo.ainvoke(Command(resume=risposta), self._config(lista_id))
        if stato.get("esito"):
            await self._dimentica(lista_id)
        return stato

    async def _dimentica(self, lista_id: uuid.UUID) -> None:
        """Cancella i checkpoint di una proposta chiusa: ciò che resta è in `shopping_list`.
        Un errore qui non annulla l'approvazione: finisce nei log col solo tipo."""
        if self._checkpointer is None:
            return
        try:
            await self._checkpointer.adelete_thread(str(lista_id))
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Checkpoint della lista non cancellati: %s", type(errore).__name__)

    async def ne_ho_ancora(self, user_id: uuid.UUID, group_id: uuid.UUID, oggi: date) -> bool:
        """«Ne ho ancora» sul gruppo (ADR 0029, punto 1), in una transazione propria; False se il
        gruppo non è dell'utente. La stima cambia al ricalcolo del grafo dopo «Togli»."""
        async with self._session_factory() as session, session.begin():
            return await segna_feedback(
                session,
                user_id=user_id,
                group_id=group_id,
                tipo=TipoFeedback.NE_HO_ANCORA,
                oggi=oggi,
            )

    async def non_lo_compro_piu(self, user_id: uuid.UUID, group_id: uuid.UUID, oggi: date) -> bool:
        """«Non lo compro più» (ADR 0029, punto 5), senza feedback, in una transazione propria;
        False se il gruppo non è dell'utente."""
        async with self._session_factory() as session, session.begin():
            return await non_lo_compro_piu(session, user_id=user_id, group_id=group_id, oggi=oggi)

    async def approvata(self, user_id: uuid.UUID) -> ListaApprovata | None:
        return await ultima_approvata(self._session_factory, user_id=user_id)


def url_libpq(database_url: str) -> str:
    """L'URL per psycopg: senza il driver di SQLAlchemy (`postgresql+asyncpg://` → `postgresql://`)."""
    return re.sub(r"^postgres(ql)?(\+\w+)?://", "postgresql://", database_url)


@asynccontextmanager
async def checkpointer_postgres(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """`AsyncPostgresSaver` su un pool psycopg piccolo (2 connessioni, pooler 5432, ADR 0001).

    Le tabelle le crea la migrazione 0006, mai `setup()`. Niente prepared statement e niente
    pipeline: il pooler di Supabase non li regge bene. Da aprire nel `lifespan` (vuole un loop).
    """
    pool = AsyncConnectionPool(
        url_libpq(database_url),
        min_size=1,
        max_size=2,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
    )
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool)
        saver.supports_pipeline = False
        yield saver
    finally:
        await pool.close()
