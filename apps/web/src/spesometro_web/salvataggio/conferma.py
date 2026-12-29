"""Conferma della bozza: nasce il `Receipt` (ticket 06); scarto della bozza (ticket 14).

Logica pura, testata in CI senza database: `decidi` (bozza da confermare, già confermata o
nessuna bozza), `da_salvare` (dalla bozza, più `risultato` e payload del `Job`, ai valori di
`Receipt` e `ReceiptLine`, o il blocco) e `messaggio_doppione` (la bozza ritrova uno scontrino
già salvato, ticket 13). `conferma_bozza` le usa dentro una sola transazione; `scarta_bozza`
(ticket 14) usa `decidi` per scartare solo una bozza `da_confermare`.

Forma di `receipt.estrazione_grezza`: `json` (il JSON redatto del modello, l'`estrazione_grezza`
del `risultato`), `modello`, `versione_prompt`, `discrepanza` (stringa decimale), `tentativi`.
Mai le correzioni; il costo resta nel `Job`. Le righe non copiano modello e prompt: si leggono
da `fonte_id` → `estrazione_grezza` del `Receipt` (ADR 0014).
"""

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from spesometro_core import Fonte, Scontrino, StatoJob, StatoProvenienza
from spesometro_core.guardrail import (
    RIGHE_MASSIME_SCONTRINO,
    conferma_scontrino,
    messaggio_rifiuto,
)
from spesometro_db.coda import FabbricaSessioni, accoda_in_sessione
from spesometro_db.models import Job, Receipt, ReceiptLine
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_web.guardrail import verifica_in_sessione
from spesometro_web.matching.esecuzione import TIPO_MATCHING, payload_matching
from spesometro_web.salvataggio.esecuzione import (
    CHIAVE_ESITO,
    CHIAVE_RECEIPT_ID,
    TIPO_ESTRAZIONE,
    ChiaveNaturale,
    EsitoBozza,
    chiave_naturale,
)
from spesometro_web.salvataggio.pulizie import bozza_scaduta
from spesometro_web.storage import ErroreStorage, Storage

log = logging.getLogger(__name__)

BOZZA_NON_VALIDA = "La bozza non è valida: correggila prima di confermare."
# Il vincolo di unicità del `Receipt` (SPEC §2.1), col nome della naming convention.
VINCOLO_CHIAVE_NATURALE = "uq_receipt_user_id_catena_data_ora_totale"


@dataclass(frozen=True, slots=True)
class Bloccata:
    """La conferma non si può fare: `messaggio` è ciò che la pagina dice."""

    messaggio: str


@dataclass(frozen=True, slots=True)
class Confermata:
    """La bozza è confermata: `receipt_id` è lo scontrino salvato (anche da una conferma prima)."""

    receipt_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class NonConfermabile:
    """Nessuna bozza da confermare: `Job` altrui o inesistente, in corso, fallito, già chiuso."""


@dataclass(frozen=True, slots=True)
class Procedi:
    """La bozza è `da_confermare`: la conferma scrive."""


def decidi(
    stato: str, risultato: Mapping[str, Any] | None
) -> Procedi | Confermata | NonConfermabile:
    """Cosa fa la conferma dato il `Job`: una seconda conferma trova l'esito già `confermata`."""
    if stato != StatoJob.DONE.value or risultato is None:
        return NonConfermabile()
    esito = risultato.get(CHIAVE_ESITO)
    if esito == EsitoBozza.DA_CONFERMARE.value:
        return Procedi()
    if esito == EsitoBozza.CONFERMATA.value:
        return Confermata(uuid.UUID(str(risultato[CHIAVE_RECEIPT_ID])))
    return NonConfermabile()


@dataclass(frozen=True, slots=True)
class ScontrinoDaSalvare:
    """Valori pronti per l'inserimento: il `Receipt` e le sue righe."""

    receipt: dict[str, Any]
    righe: list[dict[str, Any]]


def da_salvare(
    scontrino: Scontrino,
    *,
    stati: Sequence[StatoProvenienza] | None = None,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
    risultato: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> ScontrinoDaSalvare | Bloccata:
    """I valori del `Receipt` e delle sue righe, o il blocco se mancano data o ora o se le righe
    sono più di `RIGHE_MASSIME_SCONTRINO` (sconti compresi, come nel connettore).

    La bozza passa di nuovo per lo schema `Scontrino` del dominio: gli stessi range-check
    dell'estrazione, anche per una bozza modificata nella pagina. Data e ora non si deducono
    mai (SPEC §2.5): senza una delle due la conferma è bloccata. `stati` è la provenienza di
    ogni riga, nell'ordine delle righe (`rivisto` se corretta o aggiunta); senza, tutte `auto`.
    """
    try:
        scontrino = Scontrino.model_validate(scontrino.model_dump())
    except ValidationError:
        return Bloccata(BOZZA_NON_VALIDA)
    if scontrino.data is None or scontrino.ora is None:
        return Bloccata(_messaggio_data_ora(scontrino))
    quante = len(scontrino.righe) + len(scontrino.sconti_scontrino)
    if quante > RIGHE_MASSIME_SCONTRINO:
        return Bloccata(messaggio_troppe_righe(quante))
    receipt = {
        "id": receipt_id,
        "user_id": user_id,
        "catena": scontrino.catena.value,
        "data_ora": datetime.combine(scontrino.data, scontrino.ora),
        "totale": scontrino.totale,
        "impronta": payload["impronta"],
        "sconti_scontrino": [s.model_dump(mode="json") for s in scontrino.sconti_scontrino],
        "estrazione_grezza": estrazione_grezza_del_receipt(risultato),
    }
    if stati is None:
        stati = [StatoProvenienza.AUTO] * len(scontrino.righe)
    righe = [
        {
            "user_id": user_id,
            "receipt_id": receipt_id,
            "testo_grezzo": riga.testo_grezzo,
            "quantita": riga.quantita,
            "prezzo": riga.prezzo,
            "sconto": riga.sconto,
            "fonte": Fonte.SCONTRINO.value,
            "fonte_id": receipt_id,
            "stato": stato.value,
            "product_id": None,
        }
        for riga, stato in zip(scontrino.righe, stati, strict=True)
    ]
    return ScontrinoDaSalvare(receipt=receipt, righe=righe)


async def conferma_bozza(
    session_factory: FabbricaSessioni,
    storage: Storage,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    scontrino: Scontrino,
    stati: Sequence[StatoProvenienza] | None = None,
    adesso: datetime,
) -> Confermata | Bloccata | NonConfermabile:
    """Conferma la bozza `scontrino` del `Job` `job_id` dell'utente `user_id`.

    `scontrino` è la bozza come l'ha lasciata l'utente; `stati` la provenienza di ogni riga
    (vedi `da_salvare`); `adesso` l'istante della conferma, dall'orologio della pagina.

    Una bozza più vecchia di 7 giorni (`bozza_scaduta`) non si conferma anche se la passata di
    pulizia non l'ha ancora vista: la conferma scrive l'esito `scaduta` e restituisce
    `NonConfermabile`; l'originale lo toglie la pulizia.

    Una sola transazione: `Receipt`, `ReceiptLine`, il `Job` `matching_scontrino` delle righe
    (`pending`, payload con l'id del `Receipt` e il numero di righe) ed esito `confermata` con
    l'id del `Receipt` nel `risultato`. La riga del `Job` è bloccata (`FOR UPDATE`) fino al
    commit: due conferme concorrenti della stessa bozza non creano due scontrini, la seconda
    trova `confermata`.
    Poi l'eliminazione dell'originale: se fallisce lo scontrino resta salvato e ci pensa la
    pulizia. Un `Job` altrui, inesistente o senza bozza da confermare non scrive nulla.

    Tetti di spesa (S5-12): la conferma accoda il matching, quindi passa dai guardrail col suo
    costo previsto, dentro la stessa transazione e prima di scrivere. Oltre un tetto è `Bloccata`
    col messaggio del limite e la bozza resta com'è.

    Doppione (ticket 13): se l'utente ha già un `Receipt` con la stessa chiave naturale della
    bozza, cercato nella stessa transazione o segnalato dal vincolo di unicità, la conferma è
    `Bloccata` con `messaggio_doppione`: nulla si scrive, il `Job` resta `da_confermare` e
    l'originale resta nello Storage. Gli scontrini degli altri utenti non contano.
    """
    async with session_factory() as session, session.begin():
        job = (
            await session.execute(
                select(Job.stato, Job.risultato, Job.payload, Job.creato_il)
                .where(Job.id == job_id, Job.user_id == user_id, Job.tipo == TIPO_ESTRAZIONE)
                .with_for_update()
            )
        ).one_or_none()
        if job is None:
            return NonConfermabile()
        decisione = decidi(job.stato, job.risultato)
        if not isinstance(decisione, Procedi):
            return decisione
        if bozza_scaduta(
            creato_il=job.creato_il, esito=job.risultato.get(CHIAVE_ESITO), adesso=adesso
        ):
            scaduta = {**job.risultato, CHIAVE_ESITO: EsitoBozza.SCADUTA.value}
            await session.execute(update(Job).where(Job.id == job_id).values(risultato=scaduta))
            log.info("Job %s: bozza scaduta alla conferma", job_id)
            return NonConfermabile()
        receipt_id = uuid.uuid4()
        salvare = da_salvare(
            scontrino,
            stati=stati,
            user_id=user_id,
            receipt_id=receipt_id,
            risultato=job.risultato,
            payload=job.payload or {},
        )
        if isinstance(salvare, Bloccata):
            return salvare
        chiave = chiave_naturale(scontrino)
        assert chiave is not None  # `da_salvare` blocca senza data o ora
        if await receipt_con_chiave(session, user_id=user_id, chiave=chiave):
            return Bloccata(messaggio_doppione(chiave))
        rifiuto = await verifica_in_sessione(
            session,
            user_id=user_id,
            richiesta=conferma_scontrino(len(salvare.righe)),
            adesso=adesso,
        )
        if rifiuto is not None:
            return Bloccata(messaggio_rifiuto(rifiuto))
        try:
            # Un `Receipt` uguale salvato dopo il controllo: la rete è il vincolo di unicità.
            # Il savepoint lo annulla e la transazione esce senza aver scritto nulla.
            async with session.begin_nested():
                await session.execute(insert(Receipt).values(**salvare.receipt))
        except IntegrityError as errore:
            if not _viola_chiave_naturale(errore):
                raise
            return Bloccata(messaggio_doppione(chiave))
        if salvare.righe:
            await session.execute(insert(ReceiptLine), salvare.righe)
        # Il matching delle righe (ticket 08 del matching): accodato qui, così esiste solo se
        # lo scontrino è salvato; la conferma non lo aspetta.
        await accoda_in_sessione(
            session,
            user_id=user_id,
            tipo=TIPO_MATCHING,
            payload=payload_matching(receipt_id, len(salvare.righe)),
        )
        risultato = {
            **job.risultato,
            CHIAVE_ESITO: EsitoBozza.CONFERMATA.value,
            CHIAVE_RECEIPT_ID: str(receipt_id),
        }
        await session.execute(update(Job).where(Job.id == job_id).values(risultato=risultato))
        percorso = (job.payload or {}).get("percorso")
    await _elimina_originale(storage, percorso, job_id=job_id, dopo="la conferma")
    log.info("Job %s: bozza confermata", job_id)
    return Confermata(receipt_id)


async def scarta_bozza(
    session_factory: FabbricaSessioni,
    storage: Storage,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> bool:
    """Scarta la bozza del `Job` `job_id` dell'utente `user_id`; `True` se l'ha scartata.

    Si scarta solo una bozza `da_confermare` dell'utente (la stessa decisione della conferma,
    `decidi`): un `Job` altrui, inesistente, in corso, fallito o già chiuso, confermato
    compreso, non cambia. Prima l'esito `scartata` nel `risultato`, con la riga del `Job`
    bloccata (`FOR UPDATE`) come nella conferma; lo `stato` resta `done`. Poi l'eliminazione
    dell'originale: se fallisce l'esito resta e ci pensa la pulizia. Nessun `Receipt`.
    """
    async with session_factory() as session, session.begin():
        job = (
            await session.execute(
                select(Job.stato, Job.risultato, Job.payload)
                .where(Job.id == job_id, Job.user_id == user_id, Job.tipo == TIPO_ESTRAZIONE)
                .with_for_update()
            )
        ).one_or_none()
        if job is None or not isinstance(decidi(job.stato, job.risultato), Procedi):
            return False
        risultato = {**job.risultato, CHIAVE_ESITO: EsitoBozza.SCARTATA.value}
        await session.execute(update(Job).where(Job.id == job_id).values(risultato=risultato))
        percorso = (job.payload or {}).get("percorso")
    await _elimina_originale(storage, percorso, job_id=job_id, dopo="lo scarto")
    log.info("Job %s: bozza scartata", job_id)
    return True


async def _elimina_originale(
    storage: Storage, percorso: str | None, *, job_id: uuid.UUID, dopo: str
) -> None:
    """Toglie l'originale di una bozza chiusa. Se non riesce l'esito resta: lo toglie la
    pulizia (ticket 15)."""
    if not percorso:
        return
    try:
        await storage.elimina(percorso)
    except ErroreStorage:
        log.warning("Job %s: originale non eliminato dopo %s", job_id, dopo)


def messaggio_troppe_righe(quante: int) -> str:
    return (
        f"Uno scontrino può avere al massimo {RIGHE_MASSIME_SCONTRINO} righe, sconti compresi, e "
        f"questo ne ha {quante}: togline {quante - RIGHE_MASSIME_SCONTRINO} per confermare."
    )


def messaggio_doppione(chiave: ChiaveNaturale) -> str:
    """Il messaggio della conferma che ritrova uno scontrino già salvato dall'utente.

    Data, ora e totale sono quelli della bozza, uguali a quelli del `Receipt` già presente.
    """
    quando = chiave.data_ora.strftime("%d/%m/%Y %H:%M")
    totale = f"{chiave.totale:.2f}".replace(".", ",")
    return (
        f"Questo scontrino è già salvato: {quando}, totale {totale} €. "
        "Se è un altro scontrino, correggi catena, data, ora o totale."
    )


async def receipt_con_chiave(
    session: AsyncSession, *, user_id: uuid.UUID, chiave: ChiaveNaturale
) -> bool:
    """Se l'utente ha già un `Receipt` con quella chiave naturale; mai gli altri utenti."""
    trovato = await session.scalar(
        select(Receipt.id).where(
            Receipt.user_id == user_id,
            Receipt.catena == chiave.catena,
            Receipt.data_ora == chiave.data_ora,
            Receipt.totale == chiave.totale,
        )
    )
    return trovato is not None


def _viola_chiave_naturale(errore: IntegrityError) -> bool:
    """Se l'errore è la violazione del vincolo di unicità (utente, catena, data e ora, totale)."""
    causa = getattr(errore.orig, "__cause__", None)
    return getattr(causa, "constraint_name", None) == VINCOLO_CHIAVE_NATURALE


def _messaggio_data_ora(scontrino: Scontrino) -> str:
    if scontrino.data is None and scontrino.ora is None:
        manca = "mancano tutte e due"
    elif scontrino.data is None:
        manca = "manca la data"
    else:
        manca = "manca l'ora"
    return f"Per confermare servono data e ora: {manca}."


def estrazione_grezza_del_receipt(risultato: Mapping[str, Any]) -> dict[str, Any]:
    """Ciò che il modello ha letto, già redatto, con modello e versione del prompt.

    Viene dal `risultato` del `Job`, mai dalla bozza in modifica: le correzioni non entrano.
    Il costo resta nel `Job`.
    """
    return {
        "json": risultato["estrazione_grezza"],
        "modello": risultato["modello"],
        "versione_prompt": risultato["versione_prompt"],
        "discrepanza": risultato["discrepanza"],
        "tentativi": risultato["tentativi"],
    }
