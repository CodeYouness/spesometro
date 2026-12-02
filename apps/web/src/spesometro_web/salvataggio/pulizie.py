"""Pulizie del salvataggio: bozze scadute e originali rimasti nello Storage (ADR 0007, 0020).

Il worker fa una passata all'avvio e poi una ogni ora (`tocca_alla_pulizia`). Una passata:

1. **scadenza**: le bozze `da_confermare` il cui `job.creato_il` ha più di 7 giorni passano
   all'esito `scaduta`;
2. **originali rimasti**: per ogni `Job` di estrazione chiuso (confermato, scartato, duplicato,
   scaduto o fallito) l'originale viene eliminato dallo Storage, poi il `payload` del `Job` lo
   annota (`originale_eliminato`), così che le passate seguenti non lo riguardino. Lo Storage
   non elenca gli oggetti: senza l'annotazione ogni passata rifarebbe tutti i `Job` chiusi.

La passata è ripetibile: eliminare un oggetto che non c'è più non è un errore. Un errore dello
Storage su un originale non ferma gli altri; l'originale resta per la passata dopo. Le regole
stanno in funzioni pure; qui solo le letture e le scritture.
"""

import logging
import uuid
from datetime import datetime, timedelta

from spesometro_core import StatoJob
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.models import Job
from sqlalchemy import func, select, update

from spesometro_web.salvataggio.caricamento import TIPO_ESTRAZIONE
from spesometro_web.salvataggio.esecuzione import CHIAVE_ESITO, EsitoBozza
from spesometro_web.storage import ErroreStorage, Storage

log = logging.getLogger(__name__)

DURATA_BOZZA = timedelta(days=7)
INTERVALLO_PULIZIE = timedelta(hours=1)
CHIAVE_ORIGINALE_ELIMINATO = "originale_eliminato"
ESITI_CHIUSI = frozenset(
    {
        EsitoBozza.CONFERMATA.value,
        EsitoBozza.SCARTATA.value,
        EsitoBozza.DUPLICATA.value,
        EsitoBozza.SCADUTA.value,
    }
)


def bozza_scaduta(*, creato_il: datetime, esito: str | None, adesso: datetime) -> bool:
    """Una bozza `da_confermare` più vecchia di 7 giorni (da `job.creato_il`) è scaduta."""
    return esito == EsitoBozza.DA_CONFERMARE.value and adesso - creato_il > DURATA_BOZZA


def originale_da_eliminare(*, stato: str, esito: str | None) -> bool:
    """L'originale di un `Job` di estrazione chiuso si elimina; mai quello di una bozza aperta.

    Chiuso: `failed`, oppure `done` con la bozza confermata, scartata, duplicata o scaduta.
    """
    if stato == StatoJob.FAILED.value:
        return True
    return stato == StatoJob.DONE.value and esito in ESITI_CHIUSI


def tocca_alla_pulizia(*, ultima: datetime | None, adesso: datetime) -> bool:
    """Una passata all'avvio del worker (`ultima` è `None`), poi una ogni ora."""
    return ultima is None or adesso - ultima >= INTERVALLO_PULIZIE


async def esegui_pulizie(
    *, session_factory: FabbricaSessioni, storage: Storage, adesso: datetime
) -> None:
    """Una passata: prima la scadenza, così gli originali delle bozze appena scadute vanno via."""
    await scadi_bozze(session_factory, adesso=adesso)
    await elimina_originali_rimasti(session_factory, storage)


async def scadi_bozze(session_factory: FabbricaSessioni, *, adesso: datetime) -> int:
    """Le bozze `da_confermare` più vecchie di 7 giorni passano a `scaduta`; restituisce quante.

    Le righe restano bloccate fino all'aggiornamento: una conferma concorrente trova l'esito
    già cambiato, oppure la scadenza salta la bozza che la conferma tiene.
    """
    esito = Job.risultato[CHIAVE_ESITO].astext
    async with session_factory() as session, session.begin():
        righe = (
            await session.execute(
                select(Job.id, Job.creato_il, esito.label("esito"))
                .where(
                    Job.tipo == TIPO_ESTRAZIONE,
                    Job.stato == StatoJob.DONE.value,
                    esito == EsitoBozza.DA_CONFERMARE.value,
                )
                .with_for_update(skip_locked=True)
            )
        ).all()
        scadute = [
            riga.id
            for riga in righe
            if bozza_scaduta(creato_il=riga.creato_il, esito=riga.esito, adesso=adesso)
        ]
        if scadute:
            await session.execute(
                update(Job)
                .where(Job.id.in_(scadute))
                .values(
                    risultato=Job.risultato.op("||")(
                        func.jsonb_build_object(CHIAVE_ESITO, EsitoBozza.SCADUTA.value)
                    )
                )
            )
    for job_id in scadute:
        log.info("Job %s: bozza scaduta", job_id)
    return len(scadute)


async def elimina_originali_rimasti(session_factory: FabbricaSessioni, storage: Storage) -> int:
    """Elimina gli originali dei `Job` chiusi non ancora annotati; restituisce quanti."""
    async with session_factory() as session:
        righe = (
            await session.execute(
                select(
                    Job.id,
                    Job.stato,
                    Job.risultato[CHIAVE_ESITO].astext.label("esito"),
                    Job.payload["percorso"].astext.label("percorso"),
                ).where(
                    Job.tipo == TIPO_ESTRAZIONE,
                    Job.stato.in_([StatoJob.DONE.value, StatoJob.FAILED.value]),
                    ~Job.payload.has_key(CHIAVE_ORIGINALE_ELIMINATO),
                )
            )
        ).all()
    eliminati = 0
    for riga in righe:
        if riga.percorso is None or not originale_da_eliminare(stato=riga.stato, esito=riga.esito):
            continue
        try:
            await storage.elimina(riga.percorso)
        except ErroreStorage as errore:
            # Resta per la passata dopo; solo il tipo, mai il percorso o dati dello scontrino.
            log.warning("Job %s: originale non eliminato (%s)", riga.id, type(errore).__name__)
            continue
        await _annota_originale_eliminato(session_factory, riga.id)
        eliminati += 1
    return eliminati


async def _annota_originale_eliminato(session_factory: FabbricaSessioni, job_id: uuid.UUID) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                payload=Job.payload.op("||")(
                    func.jsonb_build_object(CHIAVE_ORIGINALE_ELIMINATO, True)
                )
            )
        )
