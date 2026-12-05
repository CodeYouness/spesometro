"""Il grafo della lista per le pagine: avvio, lettura della proposta aperta, risposte.

Il checkpointer si imposta nel `lifespan` dell'app (`AsyncPostgresSaver` vuole un event loop
attivo e il pool si apre lì); i test ne passano uno in memoria. Senza checkpointer la pagina
dice «non disponibile».
"""

import uuid
from datetime import date
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.lista import ListaApprovata, nuova_proposta, proposta_aperta, ultima_approvata

from spesometro_web.lista.grafo import Ricalcolo, costruisci_grafo


class ListaNonDisponibile(Exception):
    """Il grafo non ha un checkpointer (avvio non finito) o la proposta non c'è più."""


class ServizioLista:
    def __init__(self, *, session_factory: FabbricaSessioni, ricalcolo: Ricalcolo) -> None:
        self._session_factory = session_factory
        self._ricalcolo = ricalcolo
        self._grafo: CompiledStateGraph | None = None

    def imposta_checkpointer(self, checkpointer: BaseCheckpointSaver | None) -> None:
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
        lista_id = await nuova_proposta(self._session_factory, user_id=user_id)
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
        return await grafo.ainvoke(Command(resume=risposta), self._config(lista_id))

    async def approvata(self, user_id: uuid.UUID) -> ListaApprovata | None:
        return await ultima_approvata(self._session_factory, user_id=user_id)
