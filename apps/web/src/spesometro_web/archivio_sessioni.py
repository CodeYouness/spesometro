"""Le sessioni aperte fuori dal container (ADR 0042).

`app.storage.user` resta la sessione in uso, ma sta su file nel container e ogni deploy la
perde. L'archivio la ricrea e dice se vale ancora: si scrive al login, si legge quando lo storage
è vuoto e per il ricontrollo (`controllo_sessioni`), si cancella all'uscita. Un errore del
database non esce mai da qui: solo il tipo nel log.
"""

import asyncio
import logging
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Protocol

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.sessioni import (
    SessioneAperta,
    elimina_sessione,
    leggi_sessione,
    salva_sessione,
)

from spesometro_web.orologio import Orologio
from spesometro_web.sessione import DURATA_SESSIONE

log = logging.getLogger(__name__)

TIMEOUT_S = 3.0


@dataclass(frozen=True, slots=True)
class Guasto:
    """Il database non ha risposto: della sessione non si sa nulla."""


class ArchivioSessioni(Protocol):
    async def salva(self, id_sessione: str, aperta: SessioneAperta) -> bool: ...

    async def leggi(self, id_sessione: str) -> SessioneAperta | Guasto | None: ...

    async def elimina(self, id_sessione: str) -> bool: ...


class ArchivioPostgres:
    """`salva` ed `elimina` dicono se ci sono riusciti; `leggi` col database giù dà
    `Guasto`, e `None` quando la sessione non c'è o non vale più."""

    def __init__(self, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
        self._session_factory = session_factory
        self._orologio = orologio

    async def salva(self, id_sessione: str, aperta: SessioneAperta) -> bool:
        riuscito, _ = await _prova(salva_sessione(self._session_factory, id_sessione, aperta))
        return riuscito

    async def leggi(self, id_sessione: str) -> SessioneAperta | Guasto | None:
        riuscito, aperta = await _prova(
            leggi_sessione(
                self._session_factory, id_sessione, login_dopo=self._orologio() - DURATA_SESSIONE
            )
        )
        return aperta if riuscito else Guasto()

    async def elimina(self, id_sessione: str) -> bool:
        riuscito, _ = await _prova(elimina_sessione(self._session_factory, id_sessione))
        return riuscito


async def _prova[T](operazione: Awaitable[T]) -> tuple[bool, T | None]:
    try:
        async with asyncio.timeout(TIMEOUT_S):
            return True, await operazione
    except asyncio.CancelledError:
        raise
    except Exception as errore:
        log.warning("Archivio delle sessioni non raggiungibile: %s", type(errore).__name__)
        return False, None
