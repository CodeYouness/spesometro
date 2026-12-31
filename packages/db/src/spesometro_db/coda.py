"""Coda dei `Job` in Postgres con lease (SPEC §7, ADR 0020), indipendente dal tipo di lavoro.

L'istante corrente arriva sempre da chi chiama (`adesso`), così che i test spostino il tempo.
`lease_scade_il` vale per un `Job` `running` come scadenza del lease, per uno `pending` rimesso
in coda come «non prima di»: la liberazione dei lease guarda solo i `running`.
Le funzioni usano la `session_factory` ricevuta: nessun engine proprio (ADR 0001).

Durata (rifiniture 05, 9/12): il worker esegue ogni `Job` dentro `misura_esecuzione`; `completa`
e `fallisci` aggiungono allora `durata_s` (secondi, un decimale) al `risultato`. Nessuna colonna
nuova: il dato sta nel JSON, solo per i `Job` eseguiti da qui in avanti. Se l'esecuzione ha speso
aggiungono anche `pagato_il` (S5-12): la spesa appartiene al giorno in cui si paga, non a quello
in cui il lavoro è nato.

Costo dei tentativi (S5-12): i modelli segnano la spesa di ogni chiamata nell'esecuzione in corso
(`segna_spesa`). `costo_usd` è il costo dell'ultima esecuzione; quello delle precedenti sta in
`costo_tentativi_usd`, che `rimetti_in_coda` accumula e `completa` e `fallisci` conservano. Un
lease scaduto, un riavvio o un timeout del client non lasciano costo.

Esecuzione tardiva (code review, 9/12): le scritture d'esito (`completa`, `fallisci`,
`rimetti_in_coda`, `riaccoda_interrotto`) ricevono il `JobPreso` e scrivono solo se il `Job` è
ancora `running` con gli stessi `tentativi`. Con un deploy sovrapposto il nuovo processo rimette
in coda e riprende un `Job` che il vecchio sta ancora eseguendo: il `Job` torna `running`, ma con
un tentativo in più, e l'esito del vecchio processo non scrive. Con un id nudo (test, strumenti)
vale solo il controllo su `running`.

Secondo tentativo (S5-13, ADR 0044): le scritture d'esito arrivano dopo una chiamata pagata, e un
guasto breve della connessione la farebbe ripagare. Si ripetono quindi una volta
(`con_secondo_tentativo`); il controllo sopra rende innocua la ripetizione di una scrittura già
riuscita. Le varianti `..._in_sessione` non ripetono: lo fa chi apre la transazione. Col database
giù più a lungo il `Job` aspetta il lease e si ripaga.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from spesometro_core import StatoJob
from spesometro_core.numeri import decimale_dal_json
from sqlalchemy import ColumnElement, and_, case, func, insert, or_, select, update
from sqlalchemy import exc as sqlalchemy_exc
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.conti import ContoNonAttivo, conto_attivo
from spesometro_db.models import Job

log = logging.getLogger(__name__)

DURATA_LEASE = timedelta(minutes=5)
TENTATIVI_MASSIMI = 3
ATTESA_BASE = timedelta(seconds=30)
ERRORE_LEASE_SCADUTO = "lease scaduto: tentativi esauriti"
# All'avvio i `Job` rimasti `running` tornano in coda, ma non prima di questo ritardo: durante un
# deploy il vecchio processo lavora ancora (rifiniture 04, 9/12): su Render fino a 60 secondi dopo
# lo scambio, più 30 per spegnersi (ADR 0047).
RITARDO_RIPRESA_ALL_AVVIO = timedelta(seconds=180)
ERRORE_ORFANO = "interrotto da un riavvio: tentativi esauriti"
# Breve: il worker è uno, e il pool ha già aspettato una connessione prima di arrendersi.
ATTESA_SECONDO_TENTATIVO_S = 1.5

type FabbricaSessioni = async_sessionmaker[AsyncSession]

CHIAVE_DURATA = "durata_s"
CHIAVE_COSTO = "costo_usd"
CHIAVE_COSTO_TENTATIVI = "costo_tentativi_usd"
CHIAVE_PAGATO_IL = "pagato_il"
CHIAVE_ESITO = "esito"
ESITO_DA_CONFERMARE = "da_confermare"
# Larghezza fissa, sempre UTC: due istanti si confrontano come testo, senza conversioni che un
# valore rovinato farebbe fallire (`spesometro_db.guardrail`).
FORMATO_PAGATO_IL = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(slots=True)
class _Esecuzione:
    inizio: float
    orologio: Callable[[], datetime] | None
    speso: Decimal = Decimal(0)


_esecuzione: ContextVar[_Esecuzione | None] = ContextVar("esecuzione", default=None)


@contextmanager
def misura_esecuzione(orologio: Callable[[], datetime] | None = None) -> Iterator[None]:
    """Il `Job` eseguito qui dentro chiude il suo `risultato` con `durata_s` e, se ha speso, con
    `pagato_il` letto da `orologio` alla chiusura."""
    token = _esecuzione.set(_Esecuzione(time.perf_counter(), orologio))
    try:
        yield
    finally:
        _esecuzione.reset(token)


def segna_spesa(costo: Decimal) -> None:
    """Una chiamata pagata durante l'esecuzione in corso; fuori da un `Job` non fa nulla."""
    esecuzione = _esecuzione.get()
    if esecuzione is not None:
        esecuzione.speso += costo


def spesa_esecuzione() -> Decimal:
    esecuzione = _esecuzione.get()
    return Decimal(0) if esecuzione is None else esecuzione.speso


def istante_pagamento(istante: datetime) -> str:
    return istante.astimezone(UTC).strftime(FORMATO_PAGATO_IL)


def _con_misure(risultato: dict[str, Any]) -> dict[str, Any]:
    """Il `risultato` con le misure dell'esecuzione. `costo_usd` non è mai meno di quanto si è
    speso davvero: chi chiude il `Job` può non sapere di una chiamata riuscita prima dell'errore."""
    esecuzione = _esecuzione.get()
    if esecuzione is None:
        return risultato
    misure: dict[str, Any] = {CHIAVE_DURATA: round(time.perf_counter() - esecuzione.inizio, 1)}
    costo = decimale_dal_json(risultato.get(CHIAVE_COSTO)) or Decimal(0)
    if esecuzione.speso > costo:
        costo = esecuzione.speso
        misure[CHIAVE_COSTO] = str(costo)
    if esecuzione.orologio is not None and costo > 0:
        misure[CHIAVE_PAGATO_IL] = istante_pagamento(esecuzione.orologio())
    return risultato | misure


def _errore_di_connessione(errore: Exception) -> bool:
    """La connessione è caduta, è rifiutata o non si libera: riprovare ha senso. Un vincolo
    violato o un valore sbagliato no. asyncpg non traduce il rifiuto di rete (`OSError`)."""
    if isinstance(errore, sqlalchemy_exc.DBAPIError) and errore.connection_invalidated:
        return True
    return isinstance(
        errore,
        (
            sqlalchemy_exc.OperationalError,
            sqlalchemy_exc.InterfaceError,
            sqlalchemy_exc.TimeoutError,
            OSError,
        ),
    )


async def con_secondo_tentativo[T](operazione: Callable[[], Awaitable[T]]) -> T:
    """`operazione`, ripetuta una volta sola se cade la connessione al database. Deve potersi
    ripetere senza danni e non contenere mai una chiamata a un modello."""
    try:
        return await operazione()
    except (sqlalchemy_exc.DBAPIError, sqlalchemy_exc.TimeoutError, OSError) as errore:
        if not _errore_di_connessione(errore):
            raise
        log.warning("Database non raggiungibile (%s): secondo tentativo", type(errore).__name__)
    await asyncio.sleep(ATTESA_SECONDO_TENTATIVO_S)
    return await operazione()


def condizione_da_chiudere(tipo: str) -> ColumnElement[bool]:
    """Un `Job` di quel tipo ancora aperto per l'utente: `pending`, `running`, o `done` con
    esito `da_confermare` (la bozza di uno scontrino, la testata di un volantino). L'unica
    definizione: la usano le pagine e i guardrail; il filtro sull'utente resta a chi la usa."""
    return and_(
        Job.tipo == tipo,
        or_(
            Job.stato.in_([StatoJob.PENDING.value, StatoJob.RUNNING.value]),
            and_(
                Job.stato == StatoJob.DONE.value,
                Job.risultato[CHIAVE_ESITO].astext == ESITO_DA_CONFERMARE,
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class JobPreso:
    """Un `Job` appena preso da un worker: ciò che serve per eseguirlo."""

    id: uuid.UUID
    user_id: uuid.UUID
    tipo: str
    payload: dict[str, Any] | None
    tentativi: int


def stato_dopo_interruzione(tentativi_fatti: int) -> StatoJob:
    """Dove va un `Job` interrotto (lease scaduto o rimesso in coda) dati i tentativi fatti."""
    return StatoJob.PENDING if tentativi_fatti < TENTATIVI_MASSIMI else StatoJob.FAILED


def attesa_prima_del_nuovo_tentativo(tentativi_fatti: int) -> timedelta:
    """Quanto aspetta un `Job` rimesso in coda prima di poter essere ripreso.

    Cresce coi tentativi fatti (30 s, 60 s, ...): un guasto passeggero di pochi secondi (Storage
    503, rete) non brucia i tentativi in un giro del worker.
    """
    return ATTESA_BASE * tentativi_fatti


async def accoda(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    tipo: str,
    payload: dict[str, Any] | None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Nuovo `Job` `pending`; restituisce il suo id.

    `job_id` facoltativo: per chi deve conoscere l'id prima dell'inserimento (per esempio il
    percorso dell'originale nello Storage, caricato prima che il `Job` diventi prendibile).
    Un conto bloccato o eliminato nel frattempo solleva `ContoNonAttivo`.
    """
    async with session_factory() as session, session.begin():
        if not await session.scalar(select(conto_attivo(user_id))):
            raise ContoNonAttivo
        return await accoda_in_sessione(
            session, user_id=user_id, tipo=tipo, payload=payload, job_id=job_id
        )


async def accoda_in_sessione(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    tipo: str,
    payload: dict[str, Any] | None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Come `accoda`, nella transazione già aperta di chi chiama: il `Job` esiste solo se
    quella transazione va a buon fine (per esempio il matching accodato dalla conferma). Non
    guarda lo stato del conto: lo fanno gli ingressi (guardrail) e `prendi_prossimo`, così un
    lavoro già pagato si salva anche se il conto è stato bloccato intanto."""
    valori: dict[str, Any] = {"id": job_id} if job_id is not None else {}
    return await session.scalar(
        insert(Job).values(user_id=user_id, tipo=tipo, payload=payload, **valori).returning(Job.id)
    )


async def stato_del_job(
    session: AsyncSession, *, job_id: uuid.UUID, user_id: uuid.UUID
) -> StatoJob | None:
    """Lo stato del `Job` `job_id` dell'utente; `None` se non esiste o è di un altro utente
    (filtro `user_id`: mai lo stato del `Job` di un altro)."""
    stato = await session.scalar(select(Job.stato).where(Job.id == job_id, Job.user_id == user_id))
    return None if stato is None else StatoJob(stato)


async def prendi_prossimo(
    session_factory: FabbricaSessioni,
    tipi: Collection[str],
    *,
    adesso: datetime,
    priorita: Sequence[str] = (),
) -> JobPreso | None:
    """Prende il `Job` `pending` più vecchio tra i `tipi` richiesti, o `None` se non ce n'è.

    `priorita`: tipi in ordine di precedenza (rifiniture 04): prima il tipo che viene prima,
    poi i tipi non elencati; a parità di tipo, FIFO. Chi chiama decide l'ordine: la coda non
    conosce i tipi di lavoro.

    Un `Job` rimesso in coda si prende solo finita la sua attesa (`lease_scade_il <= adesso`).
    Quelli di un conto bloccato restano in coda (S5-16).
    `FOR UPDATE SKIP LOCKED`: due prese concorrenti non ottengono mai lo stesso `Job`.
    """
    candidato = (
        select(Job.id)
        .where(
            Job.stato == StatoJob.PENDING.value,
            Job.tipo.in_(list(tipi)),
            or_(Job.lease_scade_il.is_(None), Job.lease_scade_il <= adesso),
            conto_attivo(Job.user_id),
        )
        .order_by(*_ordine(priorita), Job.creato_il, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    async with session_factory() as session, session.begin():
        riga = (
            await session.execute(
                update(Job)
                .where(Job.id == candidato)
                .values(
                    stato=StatoJob.RUNNING.value,
                    tentativi=Job.tentativi + 1,
                    lease_scade_il=adesso + DURATA_LEASE,
                )
                .returning(Job.id, Job.user_id, Job.tipo, Job.payload, Job.tentativi)
            )
        ).one_or_none()
    if riga is None:
        return None
    return JobPreso(
        id=riga.id,
        user_id=riga.user_id,
        tipo=riga.tipo,
        payload=riga.payload,
        tentativi=riga.tentativi,
    )


type JobDaChiudere = JobPreso | uuid.UUID


async def completa(
    session_factory: FabbricaSessioni, job: JobDaChiudere, risultato: dict[str, Any]
) -> bool:
    """`done` con il `risultato`; il lease si azzera.

    Solo un `Job` ancora `running` e, col `JobPreso`, con gli stessi `tentativi`: un
    completamento arrivato tardi (lease scaduto o riavvio, `Job` liberato e rieseguito) non
    scrive nulla. Restituisce `True` se ha scritto.
    """
    return await _aggiorna_se_running(
        session_factory,
        job,
        stato=StatoJob.DONE.value,
        risultato=_con_misure(risultato),
        lease_scade_il=None,
    )


async def completa_in_sessione(
    session: AsyncSession, job: JobDaChiudere, risultato: dict[str, Any]
) -> bool:
    """Come `completa`, nella transazione già aperta di chi chiama: il lavoro del `Job` e la sua
    chiusura vanno insieme (per esempio il ricalcolo del magazzino)."""
    return await _aggiorna_se_running_in_sessione(
        session,
        job,
        stato=StatoJob.DONE.value,
        risultato=_con_misure(risultato),
        lease_scade_il=None,
    )


async def fallisci(
    session_factory: FabbricaSessioni,
    job: JobDaChiudere,
    errore: str,
    *,
    risultato: dict[str, Any] | None = None,
) -> bool:
    """`failed` subito con l'`errore`, qualunque sia il numero di tentativi.

    `risultato` facoltativo: ciò che il lavoro ha prodotto prima di fallire (per esempio il costo);
    senza, resta comunque la spesa dell'esecuzione, se c'è stata.
    Come `completa`, solo un `Job` ancora `running`; restituisce `True` se ha scritto.
    """
    return await _aggiorna_se_running(session_factory, job, **_valori_fallito(errore, risultato))


async def fallisci_in_sessione(
    session: AsyncSession,
    job: JobDaChiudere,
    errore: str,
    *,
    risultato: dict[str, Any] | None = None,
) -> bool:
    """Come `fallisci`, nella transazione già aperta di chi chiama."""
    return await _aggiorna_se_running_in_sessione(
        session, job, **_valori_fallito(errore, risultato)
    )


def _valori_fallito(errore: str, risultato: dict[str, Any] | None) -> dict[str, Any]:
    valori: dict[str, Any] = {
        "stato": StatoJob.FAILED.value,
        "errore": errore,
        "lease_scade_il": None,
    }
    if risultato is not None or spesa_esecuzione() > 0:
        valori["risultato"] = _con_misure(risultato or {})
    return valori


async def rimetti_in_coda(
    session_factory: FabbricaSessioni, job: JobDaChiudere, errore: str, *, adesso: datetime
) -> StatoJob | None:
    """Di nuovo `pending` se restano tentativi, altrimenti `failed` con l'`errore`.

    Un `Job` di nuovo `pending` si riprende solo dopo `attesa_prima_del_nuovo_tentativo`
    (`lease_scade_il` fa da «non prima di»). Restituisce lo stato in cui il `Job` è finito, o
    `None` se il `Job` non è più `running` o, col `JobPreso`, ha altri `tentativi` (esecuzione
    arrivata tardi): allora non scrive nulla.

    La spesa dell'esecuzione si somma ai tentativi precedenti (`costo_tentativi_usd`) e conta nel
    giorno di `adesso`.
    """

    async def scrivi() -> StatoJob | None:
        async with session_factory() as session, session.begin():
            return await rimetti_in_coda_in_sessione(session, job, errore, adesso=adesso)

    return await con_secondo_tentativo(scrivi)


async def rimetti_in_coda_in_sessione(
    session: AsyncSession, job: JobDaChiudere, errore: str, *, adesso: datetime
) -> StatoJob | None:
    """Come `rimetti_in_coda`, nella transazione già aperta di chi chiama."""
    job_id = _id_di(job)
    riga = (
        await session.execute(
            select(Job.stato, Job.tentativi, Job.risultato)
            .where(Job.id == job_id)
            .with_for_update()
        )
    ).one_or_none()
    if riga is None:
        raise LookupError(f"Job {job_id} inesistente")
    if riga.stato != StatoJob.RUNNING.value or (
        isinstance(job, JobPreso) and riga.tentativi != job.tentativi
    ):
        return None
    tentativi = riga.tentativi
    stato = stato_dopo_interruzione(tentativi)
    valori = _valori_interruzione(stato, errore)
    if stato is StatoJob.PENDING:
        valori["lease_scade_il"] = adesso + attesa_prima_del_nuovo_tentativo(tentativi)
    speso = spesa_esecuzione()
    if speso > 0:
        prima = decimale_dal_json((riga.risultato or {}).get(CHIAVE_COSTO_TENTATIVI))
        valori["risultato"] = {
            CHIAVE_COSTO_TENTATIVI: str((prima or Decimal(0)) + speso),
            CHIAVE_PAGATO_IL: istante_pagamento(adesso),
        }
    await session.execute(update(Job).where(Job.id == job_id).values(**valori))
    return stato


def _ordine(priorita: Sequence[str]) -> list[Any]:
    if not priorita:
        return []
    rango = {tipo: i for i, tipo in enumerate(priorita)}
    return [case(rango, value=Job.tipo, else_=len(priorita))]


async def riaccoda_interrotto(session_factory: FabbricaSessioni, job: JobDaChiudere) -> bool:
    """Il `Job` che il worker stava eseguendo quando è stato cancellato (spegnimento): di nuovo
    `pending` subito, i tentativi restano. Solo se ancora `running` (e, col `JobPreso`, con gli
    stessi `tentativi`); `True` se ha scritto."""
    return await _aggiorna_se_running(
        session_factory, job, stato=StatoJob.PENDING.value, lease_scade_il=None
    )


@dataclass(frozen=True, slots=True)
class JobInterrotto:
    """Un `Job` liberato dal lease scaduto o dall'avvio: di nuovo `pending`, o `failed` a tentativi
    esauriti con quell'`errore` (già scritto, o da scrivere per i tipi `chiusi_da_chi_chiama`)."""

    id: uuid.UUID
    user_id: uuid.UUID
    tipo: str
    payload: dict[str, Any] | None
    stato: StatoJob
    tentativi: int
    errore: str


async def riaccoda_all_avvio(
    session_factory: FabbricaSessioni,
    *,
    adesso: datetime,
    chiusi_da_chi_chiama: Collection[str] = (),
) -> list[JobInterrotto]:
    """All'avvio del worker i `Job` `running` sono orfani (una replica): tornano `pending`, presi
    non prima di `adesso + RITARDO_RIPRESA_ALL_AVVIO`; i tentativi restano quelli fatti, così un
    `Job` che uccide il processo finisce comunque `failed` a tentativi esauriti.

    Come `interrompi_lease_scaduti` dice quali `Job` ha toccato e come li ha lasciati, e lascia a
    chi chiama la chiusura dei tipi `chiusi_da_chi_chiama`.
    """
    async with session_factory() as session, session.begin():
        orfani = (
            await session.execute(
                select(Job.id, Job.user_id, Job.tipo, Job.payload, Job.tentativi)
                .where(Job.stato == StatoJob.RUNNING.value)
                .with_for_update(skip_locked=True)
            )
        ).all()
        return await _interrompi(
            session,
            orfani,
            errore=ERRORE_ORFANO,
            non_prima_di=adesso + RITARDO_RIPRESA_ALL_AVVIO,
            chiusi_da_chi_chiama=chiusi_da_chi_chiama,
        )


async def libera_lease_scaduti(session_factory: FabbricaSessioni, *, adesso: datetime) -> int:
    """I `Job` `running` col lease scaduto tornano `pending`, o `failed` a tentativi esauriti.

    Restituisce quanti `Job` ha toccato.
    """
    return len(await interrompi_lease_scaduti(session_factory, adesso=adesso))


async def interrompi_lease_scaduti(
    session_factory: FabbricaSessioni,
    *,
    adesso: datetime,
    chiusi_da_chi_chiama: Collection[str] = (),
) -> list[JobInterrotto]:
    """Come `libera_lease_scaduti`, ma dice quali `Job` ha toccato e come li ha lasciati.

    Un `Job` di un tipo `chiusi_da_chi_chiama` a tentativi esauriti non si scrive qui: resta
    `running` col lease scaduto, e chi chiama lo chiude insieme a ciò che ne segue (per esempio
    l'ultima pagina di un volantino col suo matching). Se non ci riesce, torna al giro dopo."""
    async with session_factory() as session, session.begin():
        scaduti = (
            await session.execute(
                select(Job.id, Job.user_id, Job.tipo, Job.payload, Job.tentativi)
                .where(Job.stato == StatoJob.RUNNING.value, Job.lease_scade_il <= adesso)
                .with_for_update(skip_locked=True)
            )
        ).all()
        return await _interrompi(
            session,
            scaduti,
            errore=ERRORE_LEASE_SCADUTO,
            non_prima_di=None,
            chiusi_da_chi_chiama=chiusi_da_chi_chiama,
        )


async def _interrompi(
    session: AsyncSession,
    righe: Sequence[Any],
    *,
    errore: str,
    non_prima_di: datetime | None,
    chiusi_da_chi_chiama: Collection[str],
) -> list[JobInterrotto]:
    interrotti = []
    for riga in righe:
        stato = stato_dopo_interruzione(riga.tentativi)
        if stato is StatoJob.PENDING or riga.tipo not in chiusi_da_chi_chiama:
            valori = _valori_interruzione(stato, errore)
            if stato is StatoJob.PENDING:
                valori["lease_scade_il"] = non_prima_di
            await session.execute(update(Job).where(Job.id == riga.id).values(**valori))
        interrotti.append(
            JobInterrotto(
                riga.id, riga.user_id, riga.tipo, riga.payload, stato, riga.tentativi, errore
            )
        )
    return interrotti


def _valori_interruzione(stato: StatoJob, errore: str) -> dict[str, Any]:
    valori: dict[str, Any] = {"stato": stato.value, "lease_scade_il": None}
    if stato is StatoJob.FAILED:
        valori["errore"] = errore
    return valori


def _spesa_dei_tentativi() -> ColumnElement[Any]:
    """Ciò che del `risultato` di prima resta sotto quello nuovo: il costo dei tentativi e il
    giorno in cui si è pagato (quello nuovo, se c'è, prevale). Mai il vecchio intero, che può
    essere un `null` JSON."""
    return func.jsonb_strip_nulls(
        func.jsonb_build_object(
            CHIAVE_COSTO_TENTATIVI,
            Job.risultato[CHIAVE_COSTO_TENTATIVI],
            CHIAVE_PAGATO_IL,
            Job.risultato[CHIAVE_PAGATO_IL],
        ),
        type_=JSONB,
    )


def _id_di(job: JobDaChiudere) -> uuid.UUID:
    return job.id if isinstance(job, JobPreso) else job


async def _aggiorna_se_running(
    session_factory: FabbricaSessioni, job: JobDaChiudere, **valori: Any
) -> bool:
    async def scrivi() -> bool:
        async with session_factory() as session, session.begin():
            return await _aggiorna_se_running_in_sessione(session, job, **valori)

    return await con_secondo_tentativo(scrivi)


async def _aggiorna_se_running_in_sessione(
    session: AsyncSession, job: JobDaChiudere, **valori: Any
) -> bool:
    condizioni = [Job.id == _id_di(job), Job.stato == StatoJob.RUNNING.value]
    if isinstance(job, JobPreso):
        condizioni.append(Job.tentativi == job.tentativi)
    if "risultato" in valori:
        valori["risultato"] = _spesa_dei_tentativi().op("||")(valori["risultato"])
    risultato = await session.execute(
        update(Job).where(*condizioni).values(**valori).returning(Job.id)
    )
    return risultato.one_or_none() is not None
