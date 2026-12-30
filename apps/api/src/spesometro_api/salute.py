"""L'esito di `/health` tenuto in memoria per pochi secondi (S5-16).

Le richieste che arrivano insieme aspettano la stessa prova: il monitor non se ne accorge e il
pool delle connessioni resta per le pagine.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable

VALIDITA_S = 5.0


class ProvaCondivisa:
    def __init__(
        self,
        prova: Callable[[], Awaitable[bool]],
        *,
        validita_s: float = VALIDITA_S,
        orologio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._prova = prova
        self._validita_s = validita_s
        self._orologio = orologio
        self._una_alla_volta = asyncio.Lock()
        self._ultimo: tuple[float, bool] | None = None

    async def esito(self) -> bool:
        async with self._una_alla_volta:
            if self._ultimo is not None and self._orologio() - self._ultimo[0] < self._validita_s:
                return self._ultimo[1]
            esito = await self._prova()
            self._ultimo = (self._orologio(), esito)
            return esito
