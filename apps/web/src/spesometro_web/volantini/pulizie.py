"""Pulizie dei volantini: preparazioni scadute e file rimasti nel bucket `flyers`.

Nella stessa passata oraria del worker che pulisce gli scontrini. Una passata:

1. **scadenza**: le preparazioni con la testata da confermare il cui `job.creato_il` ha più di
   7 giorni passano all'esito `scaduta`;
2. **file delle preparazioni chiuse** (scartate, scadute, respinte, fallite): PDF e pagine;
   delle preparazioni **confermate** il PDF e le pagine che nessun `Job` di pagina usa (un
   volantino non incluso);
3. **file delle pagine**: di un `Job` `done`, e di un `Job` `failed` il cui `Flyer` non c'è più
   (volantino eliminato). Una pagina fallita di un volantino che esiste tiene il suo file per
   la riprova, fino a 7 giorni dal caricamento (`job.creato_il` della preparazione).

Nella stessa passata, `recupera_abbinamenti`: un volantino finito a cui non è mai partito
l'abbinamento lo riceve (S5-13), al più `RECUPERI_PER_PASSATA` per volta e dentro i tetti di
spesa.

Ogni `Job` pulito viene annotato nel `payload` (`file_eliminati`), così le passate seguenti non
lo riguardano (lo Storage non elenca gli oggetti). Un file già assente non è un errore; un
errore dello Storage lascia il `Job` per la passata dopo. Nei log solo id e tipi.
"""

import logging
import uuid
from collections.abc import Collection
from datetime import datetime

from spesometro_core import StatoJob
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.models import Flyer, Job
from spesometro_db.volantini import (
    CHIAVE_ESITO,
    CHIAVE_FILE_ELIMINATI,
    CHIAVE_FLYER_ID,
    TIPO_PAGINA,
    TIPO_PREPARAZIONE,
    EsitoPreparazione,
    accoda_matching_se_finito,
    file_della_preparazione,
    volantini_senza_abbinamento,
)
from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.orm import aliased

from spesometro_web.guardrail import controllo_spesa
from spesometro_web.salvataggio.pulizie import DURATA_BOZZA
from spesometro_web.storage import ErroreStorage, Storage

log = logging.getLogger(__name__)

# Un arretrato si smaltisce in più ore: le sue chiamate non arrivano tutte insieme.
RECUPERI_PER_PASSATA = 5
# Con lo Storage giù ogni file costa un timeout, e il worker aspetta la fine della passata.
ERRORI_PER_PASSATA = 3
DURATA_PREPARAZIONE = DURATA_BOZZA  # 7 giorni, come la bozza dello scontrino
ESITI_CHIUSI = frozenset(
    {
        EsitoPreparazione.SCARTATA.value,
        EsitoPreparazione.SCADUTA.value,
        EsitoPreparazione.RESPINTA.value,
    }
)


def preparazione_scaduta(*, creato_il: datetime, esito: str | None, adesso: datetime) -> bool:
    """Una testata da confermare più vecchia di 7 giorni (da `job.creato_il`) è scaduta."""
    return (
        esito == EsitoPreparazione.DA_CONFERMARE.value and adesso - creato_il > DURATA_PREPARAZIONE
    )


async def esegui_pulizie_volantini(
    *, session_factory: FabbricaSessioni, storage: Storage, adesso: datetime
) -> None:
    """Una passata: prima la scadenza, così i file delle preparazioni appena scadute vanno via."""
    await scadi_preparazioni(session_factory, adesso=adesso)
    await elimina_file_delle_preparazioni(session_factory, storage)
    await elimina_file_delle_pagine(session_factory, storage)
    await elimina_file_delle_pagine_fallite(session_factory, storage, adesso=adesso)


async def recupera_abbinamenti(
    session_factory: FabbricaSessioni, *, adesso: datetime, esclusi: Collection[uuid.UUID]
) -> int:
    """Accoda il `matching_volantino` ai volantini finiti che non ne hanno mai avuto uno;
    restituisce a quanti, al più `RECUPERI_PER_PASSATA`. Chi è al tetto di spesa, o tutti
    all'allarme globale, aspettano una passata dopo senza occupare un posto. `esclusi`: l'account
    demo, che non paga modelli (ADR 0028)."""
    recuperati = 0
    for user_id, flyer_id in await volantini_senza_abbinamento(
        session_factory, oggi=oggi_in_italia(adesso), esclusi=esclusi
    ):
        if recuperati == RECUPERI_PER_PASSATA:
            break
        if await accoda_matching_se_finito(
            session_factory,
            user_id=user_id,
            flyer_id=flyer_id,
            solo_se_mai=True,
            controllo=controllo_spesa(user_id, adesso),
        ):
            recuperati += 1
            log.warning("Volantino %s: abbinamento mai partito, ora in coda", flyer_id)
    return recuperati


async def scadi_preparazioni(session_factory: FabbricaSessioni, *, adesso: datetime) -> int:
    esito = Job.risultato[CHIAVE_ESITO].astext
    async with session_factory() as session, session.begin():
        righe = (
            await session.execute(
                select(Job.id, Job.creato_il, esito.label("esito"))
                .where(
                    Job.tipo == TIPO_PREPARAZIONE,
                    Job.stato == StatoJob.DONE.value,
                    esito == EsitoPreparazione.DA_CONFERMARE.value,
                )
                .with_for_update(skip_locked=True)
            )
        ).all()
        scadute = [
            r.id
            for r in righe
            if preparazione_scaduta(creato_il=r.creato_il, esito=r.esito, adesso=adesso)
        ]
        if scadute:
            await session.execute(
                update(Job)
                .where(Job.id.in_(scadute))
                .values(
                    risultato=Job.risultato.op("||")(
                        func.jsonb_build_object(CHIAVE_ESITO, EsitoPreparazione.SCADUTA.value)
                    )
                )
            )
    for job_id in scadute:
        log.info("Job %s: preparazione scaduta", job_id)
    return len(scadute)


async def elimina_file_delle_preparazioni(
    session_factory: FabbricaSessioni, storage: Storage
) -> int:
    """I file delle preparazioni chiuse o confermate non ancora annotate; restituisce quante
    preparazioni sono state pulite."""
    esito = Job.risultato[CHIAVE_ESITO].astext
    async with session_factory() as session:
        righe = (
            await session.execute(
                select(Job.id, Job.stato, esito.label("esito"), Job.payload, Job.risultato).where(
                    Job.tipo == TIPO_PREPARAZIONE,
                    Job.stato.in_([StatoJob.DONE.value, StatoJob.FAILED.value]),
                    ~Job.payload.has_key(CHIAVE_FILE_ELIMINATI),
                )
            )
        ).all()
        in_uso = set(
            (
                await session.scalars(
                    select(Job.payload["percorso"].astext).where(Job.tipo == TIPO_PAGINA)
                )
            ).all()
        )
    pulite = 0
    for riga in righe:
        chiusa = riga.stato == StatoJob.FAILED.value or riga.esito in ESITI_CHIUSI
        confermata = riga.esito == EsitoPreparazione.CONFERMATA.value
        if not (chiusa or confermata):
            continue  # in attesa di conferma: i file servono ancora
        file = file_della_preparazione(riga.payload, riga.risultato)
        if confermata:
            file = [f for f in file if f not in in_uso]
        if await _elimina_e_annota(session_factory, storage, riga.id, file):
            pulite += 1
    return pulite


async def elimina_file_delle_pagine(session_factory: FabbricaSessioni, storage: Storage) -> int:
    """I file delle pagine `done` e delle pagine `failed` di volantini eliminati."""
    flyer_esiste = (
        select(Flyer.id)
        .where(
            Flyer.user_id == Job.user_id,
            cast(Flyer.id, Text) == Job.payload[CHIAVE_FLYER_ID].astext,
        )
        .exists()
    )
    async with session_factory() as session:
        righe = (
            await session.execute(
                select(Job.id, Job.payload["percorso"].astext.label("percorso")).where(
                    Job.tipo == TIPO_PAGINA,
                    ~Job.payload.has_key(CHIAVE_FILE_ELIMINATI),
                    (Job.stato == StatoJob.DONE.value)
                    | ((Job.stato == StatoJob.FAILED.value) & ~flyer_esiste),
                )
            )
        ).all()
    pulite = 0
    for riga in righe:
        file = [riga.percorso] if riga.percorso else []
        if await _elimina_e_annota(session_factory, storage, riga.id, file):
            pulite += 1
    return pulite


async def elimina_file_delle_pagine_fallite(
    session_factory: FabbricaSessioni, storage: Storage, *, adesso: datetime
) -> int:
    """I file delle pagine `failed` di volantini caricati da più di 7 giorni (`/privacy`): da
    lì «Riprova» non le prende più. Il `Job` resta bloccato mentre il file va via, così una
    riprova arrivata insieme aspetta e lo trova annotato, mai in coda senza file."""
    preparazione = aliased(Job)
    caricato_il = func.coalesce(
        select(func.min(preparazione.creato_il))
        .where(
            preparazione.user_id == Job.user_id,
            preparazione.tipo == TIPO_PREPARAZIONE,
            preparazione.risultato[CHIAVE_FLYER_ID].astext == Job.payload[CHIAVE_FLYER_ID].astext,
        )
        .scalar_subquery(),
        Job.creato_il,
    )
    da_pulire = (
        Job.tipo == TIPO_PAGINA,
        Job.stato == StatoJob.FAILED.value,
        ~Job.payload.has_key(CHIAVE_FILE_ELIMINATI),
    )
    async with session_factory() as session:
        scadute = (
            await session.scalars(
                select(Job.id).where(*da_pulire, caricato_il < adesso - DURATA_PREPARAZIONE)
            )
        ).all()
    pulite = errori = 0
    for job_id in scadute:
        if errori == ERRORI_PER_PASSATA:
            break
        async with session_factory() as session, session.begin():
            job = await session.scalar(
                select(Job).where(Job.id == job_id, *da_pulire).with_for_update(skip_locked=True)
            )
            if job is None:
                continue  # rimessa in coda nel frattempo
            percorso = (job.payload or {}).get("percorso")
            try:
                if percorso:
                    await storage.elimina(percorso)
            except ErroreStorage as errore:
                log.warning("Job %s: file non eliminato (%s)", job_id, type(errore).__name__)
                errori += 1
                continue
            job.payload = {**(job.payload or {}), CHIAVE_FILE_ELIMINATI: True}
            pulite += 1
    return pulite


async def _elimina_e_annota(
    session_factory: FabbricaSessioni, storage: Storage, job_id: uuid.UUID, file: list[str]
) -> bool:
    for percorso in file:
        try:
            await storage.elimina(percorso)
        except ErroreStorage as errore:
            log.warning("Job %s: file non eliminato (%s)", job_id, type(errore).__name__)
            return False
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                payload=Job.payload.op("||")(func.jsonb_build_object(CHIAVE_FILE_ELIMINATI, True))
            )
        )
    return True
