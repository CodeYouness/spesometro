"""Il worker: un solo task asyncio nel processo dell'app (SPEC §7, ADR 0009, ADR 0020).

Interroga la coda ogni `INTERVALLO_POLLING_S` secondi ed esegue un `Job` alla volta. A ogni giro
libera prima i lease scaduti. Prende solo i tipi per cui ha un esecutore: la coda resta di tutti
(il ricalcolo notturno la riusa con un suo tipo e un suo esecutore).

Robustezza: un'eccezione in un `Job` o nel giro non ferma il ciclo; `CancelledError` si propaga
sempre (regole NiceGUI 4.0 di `CLAUDE.md`). Un `Job` la cui esecuzione solleva resta `running`
finché il lease scade e torna in coda: la politica degli errori di un tipo di `Job` sta nel suo
esecutore (per l'estrazione, ticket 09).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import NoReturn

from spesometro_db import JobPreso, libera_lease_scaduti, prendi_prossimo
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio

log = logging.getLogger(__name__)

INTERVALLO_POLLING_S = 2.0

type Esecutore = Callable[[JobPreso], Awaitable[None]]


class Worker:
    def __init__(
        self,
        *,
        session_factory: FabbricaSessioni,
        esecutori: Mapping[str, Esecutore],
        orologio: Orologio,
        intervallo_s: float = INTERVALLO_POLLING_S,
    ) -> None:
        """`esecutori`: tipo di `Job` → funzione che lo esegue; il worker prende solo quei tipi."""
        self._session_factory = session_factory
        self._esecutori = dict(esecutori)
        self._orologio = orologio
        self._intervallo_s = intervallo_s

    async def passo(self) -> bool:
        """Libera i lease scaduti, poi prende ed esegue il prossimo `Job`, se c'è.

        Restituisce `True` se ha preso un `Job` (anche se la sua esecuzione è fallita). Un errore
        del database sale a chi chiama; uno dentro il `Job` no.
        """
        await libera_lease_scaduti(self._session_factory, adesso=self._orologio())
        job = await prendi_prossimo(self._session_factory, self._esecutori, adesso=self._orologio())
        if job is None:
            return False
        try:
            await self._esecutori[job.tipo](job)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Solo il tipo: il messaggio potrebbe portare dati dello scontrino.
            log.warning("Job %s (%s) non riuscito: %s", job.id, job.tipo, type(errore).__name__)
        return True

    async def esegui(self) -> NoReturn:
        """Il ciclo: finisce solo con la cancellazione del task (`CancelledError`)."""
        while True:
            try:
                preso = await self.passo()
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                # Database irraggiungibile o simili: si riprova al prossimo giro.
                log.warning("Giro del worker non riuscito: %s", type(errore).__name__)
                preso = False
            if not preso:
                await asyncio.sleep(self._intervallo_s)
