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

Riavvii (rifiniture 04, 9/12): all'avvio del ciclo i `Job` rimasti `running` tornano `pending`
(non prima di 180 s: durante un deploy il vecchio processo lavora ancora); col database giù il
ciclo parte lo stesso. Alla cancellazione il `Job` in corso torna `pending` subito, poi la
`CancelledError` risale. `priorita`: l'ordine dei tipi in coda, deciso da `crea_worker`.

Allarme globale di spesa (S5-12, ADR 0030): sopra l'allarme il worker lascia in coda i tipi che
pagano un modello (`TIPI_JOB_LLM`) e continua con gli altri; sotto, li riprende da solo.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import date, datetime, time
from typing import NoReturn, Protocol

from spesometro_core import StatoJob
from spesometro_core.guardrail import TIPI_JOB_LLM
from spesometro_core.scontrino import FUSO_DEGLI_SCONTRINI
from spesometro_db import JobInterrotto, JobPreso, interrompi_lease_scaduti, prendi_prossimo
from spesometro_db.coda import (
    FabbricaSessioni,
    misura_esecuzione,
    riaccoda_all_avvio,
    riaccoda_interrotto,
)

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.pulizie import tocca_alla_pulizia

log = logging.getLogger(__name__)

# A riposo è quasi tutto il traffico in uscita dell'app: circa 0,8 GB al mese (ADR 0047).
INTERVALLO_POLLING_S = 5.0
# Quanto aspetta, alla cancellazione, il ritorno in coda del `Job` in corso: lo spegnimento
# non si blocca su un database lento.
TIMEOUT_RIACCODAMENTO_S = 5.0
# Dall'ora italiana in poi il giorno si pianifica (il ricalcolo notturno alle 3).
ORA_PIANIFICAZIONE = time(3, 0)

type Esecutore = Callable[[JobPreso], Awaitable[None]]
type Chiusura = Callable[[JobInterrotto], Awaitable[None]]
type AllarmeSuperato = Callable[[], Awaitable[bool]]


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
        priorita: Sequence[str] = (),
        allarme: AllarmeSuperato | None = None,
    ) -> None:
        """`esecutori`: tipo di `Job` → funzione che lo esegue; il worker prende solo quei tipi.

        `pulizie`: la passata di pulizia, all'avvio e poi ogni ora; `None`, nessuna passata.

        `chiusure`: tipo di `Job` → come si chiude `failed` un `Job` di quel tipo a tentativi
        esauriti per il lease scaduto o un riavvio, fuori dal suo esecutore: la coda non lo
        scrive, lo fa la chiusura con ciò che ne segue (per esempio l'ultima pagina di un
        volantino, col matching di fine volantino). Gli altri tipi li chiude la coda.

        `pianificazione`: il lavoro di ogni giorno italiano, dopo le `ORA_PIANIFICAZIONE` (il
        ricalcolo notturno); `None`, nessuna pianificazione.

        `allarme`: se la spesa di oggi ha raggiunto l'allarme globale; `None`, nessun controllo.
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
        self._priorita = tuple(priorita)
        self._allarme = allarme
        self._in_attesa = False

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

    async def _tipi_da_prendere(self) -> list[str]:
        """I tipi con un esecutore, senza quelli a pagamento se l'allarme globale è superato. Il
        cambio di stato va nei log una volta, all'andata e al ritorno."""
        in_attesa = self._allarme is not None and await self._allarme()
        if in_attesa != self._in_attesa:
            self._in_attesa = in_attesa
            log.warning(
                "Allarme globale di spesa raggiunto: i lavori a pagamento aspettano"
                if in_attesa
                else "Allarme globale di spesa rientrato: i lavori a pagamento riprendono"
            )
        return [t for t in self._esecutori if not (in_attesa and t in TIPI_JOB_LLM)]

    async def passo(self) -> bool:
        """Libera i lease scaduti, poi prende ed esegue il prossimo `Job`, se c'è.

        Restituisce `True` se ha preso un `Job` (anche se la sua esecuzione è fallita). Un errore
        del database sale a chi chiama; uno dentro il `Job` no.
        """
        await self._libera_lease_scaduti()
        job = await prendi_prossimo(
            self._session_factory,
            await self._tipi_da_prendere(),
            adesso=self._orologio(),
            priorita=self._priorita,
        )
        if job is None:
            return False
        try:
            with misura_esecuzione(self._orologio):  # `durata_s` e `pagato_il`
                await self._esecutori[job.tipo](job)
        except asyncio.CancelledError:
            await self._riaccoda_interrotto(job)
            raise
        except Exception as errore:
            # Solo il tipo: il messaggio potrebbe portare dati dello scontrino.
            log.warning("Job %s (%s) non riuscito: %s", job.id, job.tipo, type(errore).__name__)
        return True

    async def _riaccoda_interrotto(self, job: JobPreso) -> None:
        """Il `Job` interrotto dalla cancellazione torna `pending`; un errore resta nei log."""
        try:
            await asyncio.wait_for(
                riaccoda_interrotto(self._session_factory, job), TIMEOUT_RIACCODAMENTO_S
            )
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning(
                "Job %s (%s) non rimesso in coda allo spegnimento: %s",
                job.id,
                job.tipo,
                type(errore).__name__,
            )

    async def riaccoda_orfani(self) -> None:
        """All'avvio: i `Job` rimasti `running` tornano in coda; quelli a tentativi esauriti si
        chiudono `failed`, con la chiusura del loro tipo come per i lease scaduti. Col database giù
        il ciclo parte lo stesso (gli orfani li libera poi il lease scaduto)."""
        try:
            orfani = await riaccoda_all_avvio(
                self._session_factory,
                adesso=self._orologio(),
                chiusi_da_chi_chiama=self._chiusure,
            )
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            log.warning("Job orfani non rimessi in coda all'avvio: %s", type(errore).__name__)
            return
        if orfani:
            log.info("Job orfani rimessi in coda all'avvio: %d", len(orfani))
        await self._chiudi_a_tentativi_esauriti(orfani)

    async def _libera_lease_scaduti(self) -> None:
        await self._chiudi_a_tentativi_esauriti(
            await interrompi_lease_scaduti(
                self._session_factory,
                adesso=self._orologio(),
                chiusi_da_chi_chiama=self._chiusure,
            )
        )

    async def _chiudi_a_tentativi_esauriti(self, interrotti: Sequence[JobInterrotto]) -> None:
        """La chiusura del suo tipo, se c'è, per ogni `Job` interrotto a tentativi esauriti. Un
        errore resta qui (nel log id e tipo) e il `Job` torna al giro dopo col lease scaduto;
        `CancelledError` sale."""
        for job in interrotti:
            chiusura = self._chiusure.get(job.tipo)
            if job.stato is not StatoJob.FAILED or chiusura is None:
                continue
            try:
                await chiusura(job)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning(
                    "Job %s (%s): chiusura non riuscita: %s",
                    job.id,
                    job.tipo,
                    type(errore).__name__,
                )

    async def esegui(self) -> NoReturn:
        """Il ciclo: finisce solo con la cancellazione del task (`CancelledError`)."""
        await self.riaccoda_orfani()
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
