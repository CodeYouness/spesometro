"""Il worker: un solo task asyncio nel processo dell'app (SPEC §7, ADR 0009, ADR 0020).

Interroga la coda ogni `INTERVALLO_POLLING_S` secondi ed esegue un `Job` alla volta. A ogni giro
libera prima i lease scaduti. Prende solo i tipi per cui ha un esecutore: la coda resta di tutti
(il ricalcolo notturno la riusa con un suo tipo e un suo esecutore).

Robustezza: un'eccezione in un `Job` o nel giro non ferma il ciclo; `CancelledError` si propaga
sempre (regole NiceGUI 4.0 di `CLAUDE.md`). Un `Job` la cui esecuzione solleva resta `running`
finché il lease scade e torna in coda: la politica degli errori di un tipo di `Job` sta nel suo
esecutore (per l'estrazione, ticket 09).

Pulizie (ticket 15): accanto al polling, il worker esegue le `pulizie` ricevute una volta
all'avvio e poi una ogni ora (`tocca_alla_pulizia`), con l'istante del suo orologio. Un errore
nella passata non ferma il polling; la passata riprova all'ora dopo.

Pianificazione giornaliera (ADR 0029 punto 6): a ogni giro, passate le `ORA_PIANIFICAZIONE`
in Italia, il worker chiama una volta la `pianificazione` ricevuta col giorno italiano e ricorda
il giorno in memoria, così non la richiama a ogni giro. All'avvio la richiama (dopo le 3): la
pianificazione dev'essere idempotente per giorno, e così un'app spenta alle 3 recupera al primo
giro. Un errore resta nei log (solo il tipo) e la pianificazione riprova al giro dopo.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime, time
from typing import NoReturn, Protocol

from spesometro_core import StatoJob
from spesometro_core.scontrino import FUSO_DEGLI_SCONTRINI
from spesometro_db import JobInterrotto, JobPreso, interrompi_lease_scaduti, prendi_prossimo
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.pulizie import tocca_alla_pulizia

log = logging.getLogger(__name__)

INTERVALLO_POLLING_S = 2.0
# Dall'ora italiana in poi il giorno si pianifica (il ricalcolo notturno alle 3).
ORA_PIANIFICAZIONE = time(3, 0)

type Esecutore = Callable[[JobPreso], Awaitable[None]]
type Chiusura = Callable[[JobInterrotto], Awaitable[None]]


class Pulizie(Protocol):
    """Una passata di pulizia all'istante `adesso`."""

    def __call__(self, *, adesso: datetime) -> Awaitable[None]: ...


class Pianificazione(Protocol):
    """Il lavoro da pianificare una volta per `giorno` italiano; idempotente per giorno."""

    def __call__(self, *, giorno: date) -> Awaitable[None]: ...


def giorno_da_pianificare(*, ultimo: date | None, adesso: datetime) -> date | None:
    """Il giorno italiano da pianificare, o `None`: prima delle `ORA_PIANIFICAZIONE` in Italia
    nulla; dopo, il giorno, se non è già `ultimo` (l'ultimo pianificato da questo worker)."""
    in_italia = adesso.astimezone(FUSO_DEGLI_SCONTRINI)
    giorno = in_italia.date()
    if in_italia.time() < ORA_PIANIFICAZIONE or giorno == ultimo:
        return None
    return giorno


class Worker:
    def __init__(
        self,
        *,
        session_factory: FabbricaSessioni,
        esecutori: Mapping[str, Esecutore],
        orologio: Orologio,
        intervallo_s: float = INTERVALLO_POLLING_S,
        pulizie: Pulizie | None = None,
        chiusure: Mapping[str, Chiusura] | None = None,
        pianificazione: Pianificazione | None = None,
    ) -> None:
        """`esecutori`: tipo di `Job` → funzione che lo esegue; il worker prende solo quei tipi.

        `pulizie`: la passata di pulizia, all'avvio e poi ogni ora; `None`, nessuna passata.

        `chiusure`: tipo di `Job` → reazione a un `Job` di quel tipo chiuso `failed` dal lease
        scaduto (tentativi esauriti), che il suo esecutore non vede: per esempio l'ultima pagina
        di un volantino, che deve accodare il matching di fine volantino.

        `pianificazione`: il lavoro di ogni giorno italiano, dopo le `ORA_PIANIFICAZIONE` (il
        ricalcolo notturno); `None`, nessuna pianificazione.
        """
        self._session_factory = session_factory
        self._esecutori = dict(esecutori)
        self._orologio = orologio
        self._intervallo_s = intervallo_s
        self._pulizie = pulizie
        self._ultima_pulizia: datetime | None = None
        self._chiusure = dict(chiusure or {})
        self._pianificazione = pianificazione
        self._ultimo_giorno_pianificato: date | None = None

    async def _pulisci_se_tocca(self) -> bool:
        """Esegue la passata di pulizia se tocca a lei; restituisce `True` se l'ha avviata.

        Un errore nella passata resta qui (la prossima è fra un'ora); `CancelledError` sale.
        """
        adesso = self._orologio()
        if self._pulizie is None or not tocca_alla_pulizia(
            ultima=self._ultima_pulizia, adesso=adesso
        ):
            return False
        self._ultima_pulizia = adesso
        try:
            await self._pulizie(adesso=adesso)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Passata di pulizia non riuscita: %s", type(errore).__name__)
        return True

    async def _pianifica_se_tocca(self) -> bool:
        """Chiama la pianificazione se tocca a lei; restituisce `True` se è riuscita.

        Il giorno si ricorda solo se riesce: dopo un errore (solo il tipo nei log) si riprova al
        giro dopo. `CancelledError` sale.
        """
        if self._pianificazione is None:
            return False
        giorno = giorno_da_pianificare(
            ultimo=self._ultimo_giorno_pianificato, adesso=self._orologio()
        )
        if giorno is None:
            return False
        try:
            await self._pianificazione(giorno=giorno)
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Pianificazione del %s non riuscita: %s", giorno, type(errore).__name__)
            return False
        self._ultimo_giorno_pianificato = giorno
        return True

    async def passo(self) -> bool:
        """Libera i lease scaduti, poi prende ed esegue il prossimo `Job`, se c'è.

        Restituisce `True` se ha preso un `Job` (anche se la sua esecuzione è fallita). Un errore
        del database sale a chi chiama; uno dentro il `Job` no.
        """
        await self._libera_lease_scaduti()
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

    async def _libera_lease_scaduti(self) -> None:
        """I lease scaduti; per ogni `Job` chiuso `failed` la reazione del suo tipo, se c'è. Un
        errore nella reazione resta qui (nel log id e tipo); `CancelledError` sale."""
        for job in await interrompi_lease_scaduti(self._session_factory, adesso=self._orologio()):
            chiusura = self._chiusure.get(job.tipo)
            if job.stato is not StatoJob.FAILED or chiusura is None:
                continue
            try:
                await chiusura(job)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning(
                    "Job %s (%s): reazione alla chiusura non riuscita: %s",
                    job.id,
                    job.tipo,
                    type(errore).__name__,
                )

    async def esegui(self) -> NoReturn:
        """Il ciclo: finisce solo con la cancellazione del task (`CancelledError`)."""
        while True:
            await self._pulisci_se_tocca()
            await self._pianifica_se_tocca()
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
