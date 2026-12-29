"""Volantini nel database: conferma della testata, offerte delle pagine, letture, eliminazione.

Spec del salvataggio dei volantini, ADR 0023. Ogni query filtra per `user_id`, tranne
`volantino_da_riusare` (riuso della lettura, ADR 0036); l'altra lettura tra utenti è il catalogo
comune (`catalogo_comune.py`, ADR 0039).
I `Job` della feature sono quattro tipi della coda comune (`coda.py`):

- `preparazione_volantino`: payload `impronta`, `formato` (`pdf` | `immagini`), `pdf` (percorso
  del PDF o `None`) e `pagine` (percorsi delle immagini caricate); `risultato` con `esito`
  (`EsitoPreparazione`), `pagine`, `numero_pagine`, la testata proposta e, confermata,
  `flyer_id` (più `offerte_riusate` se le offerte sono state copiate da un altro account,
  ADR 0036). Il `Flyer` non esiste prima della conferma.
- `estrazione_pagina_volantino`: payload `flyer_id`, `pagina` (da 1), `percorso`.
- `matching_volantino`: payload `flyer_id`; `matching_offerte_valide`: payload vuoto.

Lo stato del volantino è derivato dai suoi `Job` di pagina (nessuna colonna su `Flyer`).
"""

import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from spesometro_core import Fonte, StatoJob, StatoProvenienza
from spesometro_core.numeri import decimale_dal_json
from spesometro_core.offerte_volantino import offerta_da_salvare
from spesometro_core.testata_volantino import TestataConfermata
from spesometro_core.volantino import OffertaVolantino
from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    case,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.coda import (
    CHIAVE_COSTO_TENTATIVI,
    CHIAVE_PAGATO_IL,
    JobPreso,
    accoda_in_sessione,
    completa_in_sessione,
    con_secondo_tentativo,
    condizione_da_chiudere,
    fallisci_in_sessione,
    rimetti_in_coda_in_sessione,
)
from spesometro_db.guardrail import ControlloSpesa, costo_del_job, oltre_i_tetti
from spesometro_db.models import Flyer, Job, Offer, ProductGroup

type FabbricaSessioni = async_sessionmaker[AsyncSession]

TIPO_PREPARAZIONE = "preparazione_volantino"
TIPO_PAGINA = "estrazione_pagina_volantino"
TIPO_MATCHING_VOLANTINO = "matching_volantino"
TIPO_MATCHING_OFFERTE_VALIDE = "matching_offerte_valide"

CHIAVE_ESITO = "esito"
CHIAVE_FLYER_ID = "flyer_id"
CHIAVE_PAGINE = "pagine"
CHIAVE_IMPRONTA = "impronta"
CHIAVE_OFFERTE_RIUSATE = "offerte_riusate"
# Nel `payload` di un `Job`: i suoi file nel bucket non ci sono più.
CHIAVE_FILE_ELIMINATI = "file_eliminati"

# Riuso della lettura (ADR 0036): le colonne di contenuto di un'`Offer` che si copiano dal
# volantino di un altro account; le altre prendono valori nuovi o restano `NULL`.
COLONNE_OFFERTA_COPIATE = (
    "pagina",
    "testo_grezzo",
    "marca",
    "prezzo_confezione",
    "prezzo_unitario",
    "unita",
    "confezione_quantita",
    "confezione_unita",
    "prezzo_barrato",
    "sconto_dichiarato",
    "validita_da",
    "validita_a",
    "condizione",
    "quantita_minima",
    "limite_pezzi",
)
# Valori nuovi (`id`, `user_id`, `flyer_id`, `fonte`, `fonte_id`, `stato`, `acquisito_il`) o
# `NULL` (abbinamento ed embedding sono dell'utente: li rifà il suo `matching_volantino`).
COLONNE_OFFERTA_ESCLUSE = (
    "id",
    "user_id",
    "flyer_id",
    "fonte",
    "fonte_id",
    "stato",
    "acquisito_il",
    "group_id",
    "product_id",
    "gruppo_rifiutato_id",
    "confidenza",
    "embedding",
)

IN_CORSO = (StatoJob.PENDING.value, StatoJob.RUNNING.value)
CHIUSI = (StatoJob.DONE.value, StatoJob.FAILED.value)


class EsitoPreparazione(StrEnum):
    """Esito della preparazione nel `risultato` di un `Job` `done` (come la bozza, ADR 0020)."""

    DA_CONFERMARE = "da_confermare"
    CONFERMATA = "confermata"
    SCARTATA = "scartata"
    SCADUTA = "scaduta"
    RESPINTA = "respinta"  # oltre il tetto di pagine: niente troncamento


def payload_pagina(flyer_id: uuid.UUID, pagina: int, percorso: str) -> dict[str, Any]:
    return {CHIAVE_FLYER_ID: str(flyer_id), "pagina": pagina, "percorso": percorso}


def del_volantino(flyer_id: uuid.UUID, tipo: str = TIPO_PAGINA) -> ColumnElement[bool]:
    """I `Job` di un tipo (di default le pagine) di quel volantino; l'utente lo filtra chi
    chiama."""
    return and_(Job.tipo == tipo, Job.payload[CHIAVE_FLYER_ID].astext == str(flyer_id))


async def accoda_riprova_offerte(
    session: AsyncSession, *, user_id: uuid.UUID, controllo: ControlloSpesa | None
) -> bool:
    """Accoda un `matching_offerte_valide` per l'utente, nella transazione di chi chiama (il
    matching di uno scontrino che ha creato gruppi, la revisione che crea o cambia un gruppo),
    se non ce n'è già uno `pending`: al più uno in attesa per utente. Uno `running` non conta:
    è partito prima del gruppo nuovo e non lo vede. `True` se l'ha accodato.

    Al tetto di spesa non accoda: il lavoro dell'utente si salva comunque, e le offerte si
    riabbinano al prossimo gruppo o con «Riabbina le offerte». `controllo` `None`: nessun tetto
    (eval e strumenti da riga di comando).

    Un lock consultivo per utente, fino al commit, serializza due transazioni che lo accodano
    insieme."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:chiave, 0))"),
        {"chiave": f"{TIPO_MATCHING_OFFERTE_VALIDE}:{user_id}"},
    )
    gia = await session.scalar(
        select(Job.id)
        .where(
            Job.user_id == user_id,
            Job.tipo == TIPO_MATCHING_OFFERTE_VALIDE,
            Job.stato == StatoJob.PENDING.value,
        )
        .limit(1)
    )
    if gia is not None:
        return False
    if controllo is not None and await oltre_i_tetti(session, user_id=user_id, controllo=controllo):
        return False
    await accoda_in_sessione(
        session, user_id=user_id, tipo=TIPO_MATCHING_OFFERTE_VALIDE, payload={}
    )
    return True


def preparazione_aperta() -> ColumnElement[bool]:
    """Preparazione aperta: `pending`, `running`, o `done` con la testata da confermare."""
    return condizione_da_chiudere(TIPO_PREPARAZIONE)


@dataclass(frozen=True, slots=True)
class VolantinoSalvato:
    """Ciò che si dice di un volantino già salvato: catena e validità."""

    id: uuid.UUID
    catena: str
    validita_da: date
    validita_a: date


@dataclass(frozen=True, slots=True)
class Confermato:
    """Il `Flyer` è nato. `pagine_da_eliminare`: con `incluso` falso o con le offerte riusate
    da un altro account, tutte le pagine (nessuna estrazione); altrimenti nessuna (le elimina
    il `Job` di ogni pagina)."""

    flyer_id: uuid.UUID
    pagine_da_eliminare: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GiaSalvato:
    """Lo stesso volantino (impronta) è già tra i `Flyer` dell'utente."""

    volantino: VolantinoSalvato


@dataclass(frozen=True, slots=True)
class NonConfermabile:
    """La preparazione non è dell'utente, non esiste o non ha più la testata da confermare."""


type EsitoConferma = Confermato | GiaSalvato | NonConfermabile


async def volantino_con_impronta(
    session: AsyncSession, *, user_id: uuid.UUID, impronta: str
) -> VolantinoSalvato | None:
    riga = (
        await session.execute(
            select(Flyer.id, Flyer.catena, Flyer.validita_da, Flyer.validita_a).where(
                Flyer.user_id == user_id, Flyer.sha256 == impronta
            )
        )
    ).one_or_none()
    return None if riga is None else VolantinoSalvato(*riga)


def pagina_non_letta() -> Select[tuple[uuid.UUID]]:
    """I `Job` di pagina di un `Flyer` non `done` (in coda, in corso o falliti), correlati alla
    query di chi chiama: con `~exists(...)` restano i volantini letti per intero."""
    return (
        select(Job.id)
        .where(
            Job.user_id == Flyer.user_id,
            Job.tipo == TIPO_PAGINA,
            Job.payload[CHIAVE_FLYER_ID].astext == cast(Flyer.id, Text),
            Job.stato != StatoJob.DONE.value,
        )
        .correlate(Flyer)
    )


async def volantino_da_riusare(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    impronta: str,
    testata: TestataConfermata,
    blocca: bool = True,
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """`(user_id, flyer_id)` di un volantino di un **altro** account da cui copiare le offerte,
    o `None` (riuso della lettura, ADR 0036).

    Con il catalogo comune (ADR 0039) è l'unica query tra utenti: guarda i `Flyer` degli altri
    account e non restituisce nulla del loro contenuto, solo gli identificativi. Un donatore
    valido ha lo stesso `sha256`, è `incluso`, ha almeno un'`Offer`, nessun `Job` di pagina
    diverso da `done` (in coda, in corso o fallito) e la stessa catena e le stesse date della
    testata confermata: le date mancanti delle offerte sono riempite con quelle del `Flyer`,
    quindi con date diverse la copia sarebbe sbagliata. Un volantino che è a sua volta una copia
    (zero `Job` di pagina) vale come donatore.

    Con `blocca` il `Flyer` del donatore resta in `FOR SHARE` fino al commit: un'eliminazione
    concorrente aspetta o è già avvenuta.
    """
    con_offerte = (
        select(Offer.id)
        .where(Offer.user_id == Flyer.user_id, Offer.flyer_id == Flyer.id)
        .correlate(Flyer)
    )
    query = (
        select(Flyer.user_id, Flyer.id)
        .where(
            Flyer.sha256 == impronta,
            Flyer.user_id != user_id,
            Flyer.incluso.is_(True),
            Flyer.catena == testata.catena.value,
            Flyer.validita_da == testata.validita_da,
            Flyer.validita_a == testata.validita_a,
            exists(con_offerte),
            ~exists(pagina_non_letta()),
        )
        .order_by(Flyer.id)
        .limit(1)
    )
    if blocca:
        query = query.with_for_update(read=True, of=Flyer)
    riga = (await session.execute(query)).one_or_none()
    return None if riga is None else (riga[0], riga[1])


async def riuso_previsto(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    testata: TestataConfermata,
) -> bool:
    """Vero se la conferma di questa preparazione dell'utente, con questa testata, copierà le
    offerte di un altro account invece di accodare i `Job` di pagina: la conferma allora non
    consuma la quota (ADR 0036). Senza lock: tra il controllo e la conferma il donatore può
    sparire, e il volantino parte per la strada normale (limite accettato in ADR 0030)."""
    if not testata.incluso:
        return False
    async with session_factory() as session:
        payload = await session.scalar(
            select(Job.payload).where(
                Job.id == job_id,
                Job.user_id == user_id,
                Job.tipo == TIPO_PREPARAZIONE,
                Job.stato == StatoJob.DONE.value,
                Job.risultato[CHIAVE_ESITO].astext == EsitoPreparazione.DA_CONFERMARE.value,
            )
        )
        impronta = (payload or {}).get(CHIAVE_IMPRONTA)
        if not impronta:
            return False
        donatore = await volantino_da_riusare(
            session, user_id=user_id, impronta=impronta, testata=testata, blocca=False
        )
    return donatore is not None


async def copia_offerte(
    session: AsyncSession,
    *,
    donatore: tuple[uuid.UUID, uuid.UUID],
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
) -> int:
    """`INSERT … SELECT` delle offerte del donatore nel `Flyer` dell'utente: le colonne di
    contenuto copiate, stato `auto`, fonte `volantino`; gruppo, prodotto, rifiuto, confidenza
    ed embedding `NULL`. Le righe del donatore sono solo lette. Restituisce quante."""
    colonne = [getattr(Offer, c) for c in COLONNE_OFFERTA_COPIATE]
    righe = await session.execute(
        insert(Offer)
        .from_select(
            ["id", "user_id", "flyer_id", "fonte", "fonte_id", "stato", *COLONNE_OFFERTA_COPIATE],
            select(
                func.gen_random_uuid(),
                literal(user_id, UUID(as_uuid=True)),
                literal(flyer_id, UUID(as_uuid=True)),
                literal(Fonte.VOLANTINO.value),
                literal(flyer_id, UUID(as_uuid=True)),
                literal(StatoProvenienza.AUTO.value),
                *colonne,
            ).where(Offer.user_id == donatore[0], Offer.flyer_id == donatore[1]),
            include_defaults=False,
        )
        .returning(Offer.id)
    )
    return len(righe.all())


async def conferma_testata(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    testata: TestataConfermata,
) -> EsitoConferma:
    """Nella stessa transazione: il `Flyer` (con `numero_pagine`), un `Job` di pagina per ogni
    pagina se `incluso`, e l'esito `confermata` con `flyer_id` nel `risultato` della preparazione.

    Se un altro account ha già letto per intero lo stesso file con la stessa catena e le
    stesse date (`volantino_da_riusare`, ADR 0036), al posto dei `Job` di pagina si copiano le
    sue offerte e si accoda subito il `matching_volantino` dell'utente; nel `risultato` va
    `offerte_riusate` e tutte le pagine sono da eliminare.

    Il `Job` di preparazione resta bloccato fino al commit: una seconda conferma o uno scarto
    concorrenti trovano l'esito già cambiato. Un volantino con la stessa impronta già salvato
    → `GiaSalvato`, nulla scritto.
    """
    async with session_factory() as session, session.begin():
        riga = (
            await session.execute(
                select(Job.payload, Job.risultato)
                .where(
                    Job.id == job_id,
                    Job.user_id == user_id,
                    Job.tipo == TIPO_PREPARAZIONE,
                    Job.stato == StatoJob.DONE.value,
                    Job.risultato[CHIAVE_ESITO].astext == EsitoPreparazione.DA_CONFERMARE.value,
                )
                .with_for_update()
            )
        ).one_or_none()
        if riga is None:
            return NonConfermabile()
        impronta = (riga.payload or {})[CHIAVE_IMPRONTA]
        pagine: list[str] = list((riga.risultato or {}).get(CHIAVE_PAGINE, []))
        gia = await volantino_con_impronta(session, user_id=user_id, impronta=impronta)
        if gia is not None:
            return GiaSalvato(gia)
        flyer_id = await session.scalar(
            insert(Flyer)
            .values(
                user_id=user_id,
                catena=testata.catena.value,
                insegna=testata.insegna,
                validita_da=testata.validita_da,
                validita_a=testata.validita_a,
                tipo=testata.tipo.value,
                numero_pagine=len(pagine),
                url_origine=testata.url_origine,
                sha256=impronta,
                incluso=testata.incluso,
            )
            .returning(Flyer.id)
        )
        esito: list[Any] = [
            CHIAVE_ESITO,
            EsitoPreparazione.CONFERMATA.value,
            CHIAVE_FLYER_ID,
            str(flyer_id),
        ]
        riusate: int | None = None
        if testata.incluso:
            donatore = await volantino_da_riusare(
                session, user_id=user_id, impronta=impronta, testata=testata
            )
            if donatore is not None:
                riusate = await copia_offerte(
                    session, donatore=donatore, user_id=user_id, flyer_id=flyer_id
                )
                await accoda_in_sessione(
                    session,
                    user_id=user_id,
                    tipo=TIPO_MATCHING_VOLANTINO,
                    payload={CHIAVE_FLYER_ID: str(flyer_id)},
                )
                esito += [CHIAVE_OFFERTE_RIUSATE, riusate]
            else:
                for numero, percorso in enumerate(pagine, start=1):
                    await accoda_in_sessione(
                        session,
                        user_id=user_id,
                        tipo=TIPO_PAGINA,
                        payload=payload_pagina(flyer_id, numero, percorso),
                    )
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(risultato=Job.risultato.op("||")(func.jsonb_build_object(*esito)))
        )
    estratto = testata.incluso and riusate is None
    return Confermato(flyer_id, () if estratto else tuple(pagine))


def valori_offerta(
    offerta: OffertaVolantino,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
    pagina: int,
    validita_volantino: tuple[date, date],
) -> dict[str, Any]:
    """I valori della riga `offer` di un'offerta valida: stato `auto`, fonte `volantino` col
    riferimento al `Flyer`, nessun gruppo né confidenza finché non c'è un abbinamento."""
    salvata = offerta_da_salvare(offerta, validita_volantino=validita_volantino)
    return {
        "user_id": user_id,
        "flyer_id": flyer_id,
        "pagina": pagina,
        "testo_grezzo": salvata.testo_grezzo,
        "marca": salvata.marca,
        "prezzo_confezione": salvata.prezzo_confezione,
        "prezzo_unitario": salvata.prezzo_unitario,
        "unita": salvata.unita.value if salvata.unita else None,
        "confezione_quantita": salvata.confezione_quantita,
        "confezione_unita": salvata.confezione_unita.value if salvata.confezione_unita else None,
        "prezzo_barrato": salvata.prezzo_barrato,
        "sconto_dichiarato": salvata.sconto_dichiarato,
        "validita_da": salvata.validita_da,
        "validita_a": salvata.validita_a,
        "condizione": salvata.condizione.value,
        "quantita_minima": salvata.quantita_minima,
        "limite_pezzi": salvata.limite_pezzi,
        "fonte": Fonte.VOLANTINO.value,
        "fonte_id": flyer_id,
        "stato": StatoProvenienza.AUTO.value,
        "confidenza": None,
    }


async def _blocca_volantino(
    session: AsyncSession, *, user_id: uuid.UUID, flyer_id: uuid.UUID
) -> tuple[date, date] | None:
    """La validità del `Flyer`, bloccato fino al commit; `None` se è stato eliminato. Sempre
    prima dei suoi `Job`, come in `elimina_volantino`: lo stesso ordine evita attese incrociate."""
    riga = (
        await session.execute(
            select(Flyer.validita_da, Flyer.validita_a)
            .where(Flyer.id == flyer_id, Flyer.user_id == user_id)
            .with_for_update()
        )
    ).one_or_none()
    return None if riga is None else (riga.validita_da, riga.validita_a)


async def _riscrivi_offerte(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
    pagina: int,
    offerte: Sequence[OffertaVolantino],
    validita: tuple[date, date],
) -> None:
    """Le offerte della pagina al posto di quelle che ha già: rileggerla non le raddoppia."""
    await session.execute(
        delete(Offer).where(
            Offer.user_id == user_id, Offer.flyer_id == flyer_id, Offer.pagina == pagina
        )
    )
    if offerte:
        await session.execute(
            insert(Offer),
            [
                valori_offerta(
                    o,
                    user_id=user_id,
                    flyer_id=flyer_id,
                    pagina=pagina,
                    validita_volantino=validita,
                )
                for o in offerte
            ],
        )


async def completa_pagina(
    session_factory: FabbricaSessioni,
    job: JobPreso,
    *,
    flyer_id: uuid.UUID,
    pagina: int,
    offerte: Sequence[OffertaVolantino],
    risultato: dict[str, Any],
) -> bool:
    """La pagina letta, in una sola transazione (S5-13): `Job` `done`, le sue offerte e, se era
    l'ultima aperta, il `matching_volantino`: la chiusura dell'ultima pagina e l'accodamento
    dell'abbinamento riescono o falliscono insieme.

    `False`, e nulla scritto, se il `Job` non è più di questa esecuzione: chi arriva tardi non
    riscrive offerte già abbinate. Al `risultato` si aggiunge `offerte_salvate` e, se il `Flyer`
    non c'è più, `volantino_eliminato`."""

    async def scrivi() -> bool:
        async with session_factory() as session, session.begin():
            validita = await _blocca_volantino(session, user_id=job.user_id, flyer_id=flyer_id)
            esito = (
                {"offerte_salvate": len(offerte)}
                if validita is not None
                else {"offerte_salvate": 0, "volantino_eliminato": True}
            )
            if not await completa_in_sessione(session, job, risultato | esito):
                return False
            if validita is not None:
                await _riscrivi_offerte(
                    session,
                    user_id=job.user_id,
                    flyer_id=flyer_id,
                    pagina=pagina,
                    offerte=offerte,
                    validita=validita,
                )
                await _accoda_matching_se_finito(session, user_id=job.user_id, flyer_id=flyer_id)
            return True

    return await con_secondo_tentativo(scrivi)


async def pagina_non_riuscita(
    session_factory: FabbricaSessioni,
    job: JobPreso,
    *,
    flyer_id: uuid.UUID,
    errore: str,
    definitivo: bool,
    adesso: datetime,
    risultato: dict[str, Any] | None = None,
) -> StatoJob | None:
    """La pagina non letta: `failed` subito se `definitivo`, altrimenti di nuovo in coda finché
    restano tentativi. Se si chiude ed era l'ultima aperta, il `matching_volantino` va nella
    stessa transazione. Lo stato in cui è finita, o `None` come `rimetti_in_coda`."""

    async def scrivi() -> StatoJob | None:
        async with session_factory() as session, session.begin():
            await _blocca_volantino(session, user_id=job.user_id, flyer_id=flyer_id)
            stato: StatoJob | None
            if definitivo:
                scritto = await fallisci_in_sessione(session, job, errore, risultato=risultato)
                stato = StatoJob.FAILED if scritto else None
            else:
                stato = await rimetti_in_coda_in_sessione(session, job, errore, adesso=adesso)
            if stato is StatoJob.FAILED:
                await _accoda_matching_se_finito(session, user_id=job.user_id, flyer_id=flyer_id)
            return stato

    return await con_secondo_tentativo(scrivi)


async def volantini_senza_abbinamento(
    session_factory: FabbricaSessioni, *, oggi: date, esclusi: Collection[uuid.UUID]
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """`(user_id, flyer_id)` dei volantini finiti a cui non è mai partito l'abbinamento: inclusi,
    non scaduti, con almeno una pagina chiusa, nessuna aperta e nessun `matching_volantino` in
    qualunque stato; prima quelli che scadono prima. Un volantino senza `Job` di pagina (demo,
    copie) non c'entra."""

    def con_job(tipo: str, *condizioni: ColumnElement[bool]) -> ColumnElement[bool]:
        return exists(
            select(Job.id)
            .where(
                Job.user_id == Flyer.user_id,
                Job.tipo == tipo,
                Job.payload[CHIAVE_FLYER_ID].astext == cast(Flyer.id, Text),
                *condizioni,
            )
            .correlate(Flyer)
        )

    async with session_factory() as session:
        righe = await session.execute(
            select(Flyer.user_id, Flyer.id)
            .where(
                Flyer.incluso.is_(True),
                Flyer.validita_a >= oggi,
                Flyer.user_id.not_in(list(esclusi)),
                con_job(TIPO_PAGINA, Job.stato.in_(CHIUSI)),
                ~con_job(TIPO_PAGINA, Job.stato.in_(IN_CORSO)),
                ~con_job(TIPO_MATCHING_VOLANTINO),
            )
            .order_by(Flyer.validita_a, Flyer.id)
        )
        return [(r[0], r[1]) for r in righe]


async def accoda_matching_se_finito(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
    solo_se_mai: bool = False,
    controllo: ControlloSpesa | None = None,
) -> bool:
    """Se nessun `Job` di pagina del volantino è ancora aperto, accoda un `matching_volantino`
    (uno solo: non se ce n'è già uno in attesa; uno in corso ha già letto le offerte e non vede
    quelle di una pagina riprovata). Restituisce `True` se l'ha accodato.

    Il `Flyer` resta bloccato fino al commit: due pagine che si chiudono insieme non accodano
    due matching. Un `Flyer` eliminato non accoda nulla. Con `solo_se_mai` basta un matching
    precedente, in qualunque stato, per non accodare (il recupero orario). Con `controllo` non
    accoda ai tetti di spesa, come la riprova delle offerte.
    """
    async with session_factory() as session, session.begin():
        return await _accoda_matching_se_finito(
            session,
            user_id=user_id,
            flyer_id=flyer_id,
            solo_se_mai=solo_se_mai,
            controllo=controllo,
        )


async def _accoda_matching_se_finito(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID,
    solo_se_mai: bool = False,
    controllo: ControlloSpesa | None = None,
) -> bool:
    esiste = await session.scalar(
        select(Flyer.id)
        .where(Flyer.id == flyer_id, Flyer.user_id == user_id, Flyer.incluso.is_(True))
        .with_for_update()
    )
    if esiste is None:
        return False
    matching = del_volantino(flyer_id, TIPO_MATCHING_VOLANTINO)
    if not solo_se_mai:
        matching = matching & (Job.stato == StatoJob.PENDING.value)
    aperti = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.user_id == user_id,
            (Job.stato.in_(IN_CORSO) & del_volantino(flyer_id, TIPO_PAGINA)) | matching,
        )
    )
    if aperti:
        return False
    if controllo is not None and await oltre_i_tetti(session, user_id=user_id, controllo=controllo):
        return False
    await accoda_in_sessione(
        session,
        user_id=user_id,
        tipo=TIPO_MATCHING_VOLANTINO,
        payload={CHIAVE_FLYER_ID: str(flyer_id)},
    )
    return True


@dataclass(frozen=True, slots=True)
class ConteggiPagine:
    """I `Job` di pagina di un volantino per stato."""

    totale: int = 0
    fatte: int = 0
    fallite: int = 0
    senza_file: int = 0
    """Le fallite di cui non c'è più il file: non si possono riprovare (S5-17)."""

    @property
    def in_corso(self) -> int:
        return self.totale - self.fatte - self.fallite

    @property
    def riprovabili(self) -> int:
        return self.fallite - self.senza_file


@dataclass(frozen=True, slots=True)
class VolantinoLetto:
    """Un volantino dell'utente come lo mostrano le pagine."""

    id: uuid.UUID
    catena: str
    insegna: str | None
    validita_da: date
    validita_a: date
    tipo: str
    incluso: bool
    numero_pagine: int | None
    url_origine: str | None
    pagine: ConteggiPagine
    offerte: int
    abbinate: int
    scartate: dict[str, int]
    """Offerte scartate dall'estrazione per motivo, dai `risultato` delle pagine fatte."""
    consumo: "ConsumoPagine | None" = None
    """Modello, durata e costo delle pagine (rifiniture 05); `None` se nessuna pagina li ha."""
    riusate: int | None = None
    """Offerte copiate da una lettura già fatta da un altro account (ADR 0036); `None` se il
    volantino è stato letto pagina per pagina."""


@dataclass(frozen=True, slots=True)
class ConsumoPagine:
    """Somma dei `risultato` delle pagine: modello (l'ultimo letto), secondi (`durata_s`, o
    `tempo_s` per le pagine di prima del 9/12), costo in dollari."""

    modello: str | None
    durata_s: float | None
    costo_usd: Decimal | None


async def _conteggi_pagine(
    session: AsyncSession, *, user_id: uuid.UUID, flyer_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[ConteggiPagine, dict[str, int], "ConsumoPagine | None"]]:
    righe = (
        await session.execute(
            select(
                Job.payload[CHIAVE_FLYER_ID].astext,
                Job.stato,
                Job.risultato,
                Job.payload.has_key(CHIAVE_FILE_ELIMINATI),
            ).where(
                Job.user_id == user_id,
                Job.tipo == TIPO_PAGINA,
                Job.payload[CHIAVE_FLYER_ID].astext.in_([str(f) for f in flyer_ids]),
            )
        )
    ).all()
    grezzi: dict[uuid.UUID, dict[str, Any]] = {
        f: {
            "totale": 0,
            "fatte": 0,
            "fallite": 0,
            "senza_file": 0,
            "scartate": {},
            "consumo": [None, None, None],
        }
        for f in flyer_ids
    }
    for flyer, stato, risultato, senza_file in righe:
        conto = grezzi[uuid.UUID(flyer)]
        conto["totale"] += 1
        _somma_consumo(conto["consumo"], risultato or {})
        if stato == StatoJob.DONE.value:
            conto["fatte"] += 1
            for motivo, n in ((risultato or {}).get("scartate_per_motivo") or {}).items():
                conto["scartate"][motivo] = conto["scartate"].get(motivo, 0) + int(n)
        elif stato == StatoJob.FAILED.value:
            conto["fallite"] += 1
            conto["senza_file"] += senza_file
    return {
        f: (
            ConteggiPagine(c["totale"], c["fatte"], c["fallite"], c["senza_file"]),
            c["scartate"],
            ConsumoPagine(
                c["consumo"][0],
                None if c["consumo"][1] is None else float(c["consumo"][1]),
                c["consumo"][2],
            )
            if c["consumo"][0]
            else None,
        )
        for f, c in grezzi.items()
    }


async def _offerte_riusate(
    session: AsyncSession, *, user_id: uuid.UUID, flyer_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """`offerte_riusate` dal `risultato` delle preparazioni confermate dell'utente, per
    volantino: solo quelli nati da un riuso della lettura (ADR 0036)."""
    if not flyer_ids:
        return {}
    righe = (
        await session.execute(
            select(
                Job.risultato[CHIAVE_FLYER_ID].astext,
                Job.risultato[CHIAVE_OFFERTE_RIUSATE].astext,
            ).where(
                Job.user_id == user_id,
                Job.tipo == TIPO_PREPARAZIONE,
                Job.risultato[CHIAVE_FLYER_ID].astext.in_([str(f) for f in flyer_ids]),
                Job.risultato.has_key(CHIAVE_OFFERTE_RIUSATE),
            )
        )
    ).all()
    return {uuid.UUID(flyer): int(n) for flyer, n in righe}


def _somma_consumo(somma: list[Any], risultato: dict[str, Any]) -> None:
    modello = risultato.get("modello")
    if isinstance(modello, str) and modello:
        somma[0] = modello
    durata = decimale_dal_json(risultato.get("durata_s", risultato.get("tempo_s")))
    if durata is not None:
        somma[1] = (somma[1] or Decimal(0)) + durata
    costo = decimale_dal_json(risultato.get("costo_usd"))
    if costo is not None:
        somma[2] = (somma[2] or Decimal(0)) + costo


async def volantini_dell_utente(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID | None = None,
) -> list[VolantinoLetto]:
    """I volantini dell'utente (o solo `flyer_id`, se suo), dal più recente per validità."""
    async with session_factory() as session:
        filtro = [Flyer.user_id == user_id]
        if flyer_id is not None:
            filtro.append(Flyer.id == flyer_id)
        offerte = (
            select(
                Offer.flyer_id,
                func.count().label("offerte"),
                func.count(Offer.group_id).label("abbinate"),
            )
            .where(Offer.user_id == user_id)
            .group_by(Offer.flyer_id)
            .subquery()
        )
        righe = (
            await session.execute(
                select(
                    Flyer,
                    func.coalesce(offerte.c.offerte, 0),
                    func.coalesce(offerte.c.abbinate, 0),
                )
                .outerjoin(offerte, offerte.c.flyer_id == Flyer.id)
                .where(*filtro)
                .order_by(Flyer.validita_a.desc(), Flyer.catena, Flyer.id)
            )
        ).all()
        conteggi = await _conteggi_pagine(
            session, user_id=user_id, flyer_ids=[r[0].id for r in righe]
        )
        riusate = await _offerte_riusate(
            session, user_id=user_id, flyer_ids=[r[0].id for r in righe]
        )
    return [
        VolantinoLetto(
            id=f.id,
            catena=f.catena,
            insegna=f.insegna,
            validita_da=f.validita_da,
            validita_a=f.validita_a,
            tipo=f.tipo,
            incluso=f.incluso,
            numero_pagine=f.numero_pagine,
            url_origine=f.url_origine,
            pagine=conteggi[f.id][0],
            offerte=n_offerte,
            abbinate=n_abbinate,
            scartate=conteggi[f.id][1],
            consumo=conteggi[f.id][2],
            riusate=riusate.get(f.id),
        )
        for f, n_offerte, n_abbinate in righe
    ]


async def volantino_letto(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, flyer_id: uuid.UUID
) -> VolantinoLetto | None:
    """Il volantino `flyer_id` se è dell'utente; altrimenti `None` (altrui e inesistente sono
    indistinguibili)."""
    trovati = await volantini_dell_utente(session_factory, user_id=user_id, flyer_id=flyer_id)
    return trovati[0] if trovati else None


@dataclass(frozen=True, slots=True)
class PreparazioneLetta:
    id: uuid.UUID
    stato: str
    risultato: dict[str, Any] | None
    errore: str | None

    @property
    def esito(self) -> str | None:
        return (self.risultato or {}).get(CHIAVE_ESITO)


async def preparazione_letta(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, job_id: uuid.UUID
) -> PreparazioneLetta | None:
    """Il `Job` di preparazione `job_id` se è dell'utente; altrimenti `None`."""
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(Job.id, Job.stato, Job.risultato, Job.errore).where(
                    Job.id == job_id, Job.user_id == user_id, Job.tipo == TIPO_PREPARAZIONE
                )
            )
        ).one_or_none()
    return None if riga is None else PreparazioneLetta(*riga)


async def preparazioni_aperte(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID
) -> list[PreparazioneLetta]:
    """Le preparazioni aperte dell'utente (in corso o con la testata da confermare), dalla più
    recente: la home le elenca accanto alle bozze degli scontrini."""
    async with session_factory() as session:
        righe = (
            await session.execute(
                select(Job.id, Job.stato, Job.risultato, Job.errore)
                .where(preparazione_aperta(), Job.user_id == user_id)
                .order_by(Job.creato_il.desc(), Job.id)
            )
        ).all()
    return [PreparazioneLetta(*r) for r in righe]


def file_della_preparazione(
    payload: dict[str, Any] | None, risultato: dict[str, Any] | None
) -> list[str]:
    """Tutti i file di una preparazione: il PDF caricato e le pagine (caricate o rasterizzate)."""
    file = [p for p in [(payload or {}).get("pdf")] if p]
    for fonte in (payload, risultato):
        for percorso in (fonte or {}).get(CHIAVE_PAGINE) or []:
            if percorso not in file:
                file.append(percorso)
    return file


async def chiudi_preparazione(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    esito: EsitoPreparazione = EsitoPreparazione.SCARTATA,
) -> list[str] | None:
    """La testata da confermare passa all'`esito` (di default `scartata`); restituisce i file
    da eliminare, o `None` se la preparazione non è dell'utente o non è più da confermare."""
    async with session_factory() as session, session.begin():
        riga = (
            await session.execute(
                select(Job.payload, Job.risultato)
                .where(
                    Job.id == job_id,
                    Job.user_id == user_id,
                    Job.tipo == TIPO_PREPARAZIONE,
                    Job.stato == StatoJob.DONE.value,
                    Job.risultato[CHIAVE_ESITO].astext == EsitoPreparazione.DA_CONFERMARE.value,
                )
                .with_for_update()
            )
        ).one_or_none()
        if riga is None:
            return None
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                risultato=Job.risultato.op("||")(func.jsonb_build_object(CHIAVE_ESITO, esito.value))
            )
        )
    return file_della_preparazione(riga.payload, riga.risultato)


async def riprova_pagine_fallite(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, flyer_id: uuid.UUID
) -> int:
    """Rimette in coda solo i `Job` di pagina `failed` del volantino dell'utente che hanno ancora
    il file, con i tentativi azzerati; restituisce quanti. A fine giro si accoda un nuovo
    `matching_volantino`. Il costo del giro fallito passa tra i tentativi precedenti, nel giorno
    in cui si è pagato."""
    costo = costo_del_job()
    pagato = func.jsonb_strip_nulls(
        func.jsonb_build_object(
            CHIAVE_COSTO_TENTATIVI,
            case((costo > 0, cast(costo, Text))),
            CHIAVE_PAGATO_IL,
            Job.risultato[CHIAVE_PAGATO_IL],
        )
    )
    async with session_factory() as session, session.begin():
        righe = await session.execute(
            update(Job)
            .where(
                Job.user_id == user_id,
                Job.stato == StatoJob.FAILED.value,
                ~Job.payload.has_key(CHIAVE_FILE_ELIMINATI),
                del_volantino(flyer_id),
            )
            .values(
                stato=StatoJob.PENDING.value,
                tentativi=0,
                errore=None,
                lease_scade_il=None,
                risultato=pagato,
            )
            .returning(Job.id)
        )
        return len(righe.all())


async def elimina_volantino(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, flyer_id: uuid.UUID
) -> list[str] | None:
    """Cancella il `Flyer` dell'utente con le sue `Offer` (a cascata) e i `Job` del volantino
    ancora aperti; restituisce i file delle pagine da togliere dal bucket, o `None` se il
    volantino non è suo. I `Job` chiusi restano (costi e conteggi); i loro file, se rimasti,
    sono nell'elenco. Dopo, lo stesso file si può ricaricare."""
    async with session_factory() as session, session.begin():
        esiste = await session.scalar(
            select(Flyer.id).where(Flyer.id == flyer_id, Flyer.user_id == user_id).with_for_update()
        )
        if esiste is None:
            return None
        percorsi = (
            await session.scalars(
                select(Job.payload["percorso"].astext).where(
                    Job.user_id == user_id, del_volantino(flyer_id)
                )
            )
        ).all()
        await session.execute(
            delete(Job).where(
                Job.user_id == user_id,
                Job.stato.in_(IN_CORSO),
                del_volantino(flyer_id) | del_volantino(flyer_id, TIPO_MATCHING_VOLANTINO),
            )
        )
        await session.execute(delete(Flyer).where(Flyer.id == flyer_id, Flyer.user_id == user_id))
    return [p for p in percorsi if p]


# --- `/offerte` e «non è questo» (ticket 10) -------------------------------------------------


@dataclass(frozen=True, slots=True)
class OffertaLetta:
    """Un'offerta valida per `/offerte`, con la catena del `Flyer` e il nome del gruppo."""

    id: uuid.UUID
    catena: str
    testo_grezzo: str
    marca: str | None
    prezzo_confezione: Decimal | None
    prezzo_unitario: Decimal | None
    unita: str | None
    condizione: str
    quantita_minima: int | None
    limite_pezzi: int | None
    validita_da: date | None
    validita_a: date | None
    group_id: uuid.UUID | None
    nome_gruppo: str | None
    confidenza: Decimal | None
    # Per il verdetto (ADR 0024): stato dell'abbinamento, unità del gruppo, confezione, sconto.
    stato: str = StatoProvenienza.AUTO.value
    unita_base_gruppo: str | None = None
    confezione_quantita: Decimal | None = None
    confezione_unita: str | None = None
    sconto_dichiarato: Decimal | None = None
    # Per le fonti della chat (ADR 0031).
    pagina: int | None = None
    # Per il filtro per categoria della chat: la categoria del gruppo abbinato.
    categoria_gruppo: str | None = None
    # Il volantino ufficiale, che fa fede (ADR 0039): l'indirizzo scritto alla conferma.
    url_origine: str | None = None


def _offerte_lette() -> Any:
    """La `SELECT` di `OffertaLetta`: offerta, catena del `Flyer`, gruppo se abbinata."""
    return (
        select(
            Offer.id,
            Flyer.catena,
            Flyer.url_origine,
            Offer.testo_grezzo,
            Offer.marca,
            Offer.prezzo_confezione,
            Offer.prezzo_unitario,
            Offer.unita,
            Offer.condizione,
            Offer.quantita_minima,
            Offer.limite_pezzi,
            Offer.validita_da,
            Offer.validita_a,
            Offer.group_id,
            ProductGroup.nome.label("nome_gruppo"),
            Offer.confidenza,
            Offer.stato,
            ProductGroup.unita_base.label("unita_base_gruppo"),
            Offer.confezione_quantita,
            Offer.confezione_unita,
            Offer.sconto_dichiarato,
            Offer.pagina,
            ProductGroup.categoria.label("categoria_gruppo"),
        )
        .join(Flyer, (Flyer.user_id == Offer.user_id) & (Flyer.id == Offer.flyer_id))
        .outerjoin(
            ProductGroup,
            (ProductGroup.user_id == Offer.user_id) & (ProductGroup.id == Offer.group_id),
        )
    )


async def offerte_valide(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, oggi: date
) -> list[OffertaLetta]:
    """Le offerte dell'utente valide `oggi` (`validita_da` ≤ oggi ≤ `validita_a`), con o senza
    gruppo; l'ordine lo decide la pagina."""
    async with session_factory() as session:
        righe = await session.execute(
            _offerte_lette().where(
                Offer.user_id == user_id,
                Offer.validita_da <= oggi,
                Offer.validita_a >= oggi,
            )
        )
        return [OffertaLetta(**r._mapping) for r in righe]


async def offerte_per_id(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, ids: Iterable[uuid.UUID]
) -> list[OffertaLetta]:
    """Le offerte dell'utente con questi id (valide o no), in ordine qualunque; mai quelle di
    altri utenti."""
    ids = list(ids)
    if not ids:
        return []
    async with session_factory() as session:
        righe = await session.execute(
            _offerte_lette().where(Offer.user_id == user_id, Offer.id.in_(ids))
        )
        return [OffertaLetta(**r._mapping) for r in righe]


@dataclass(frozen=True, slots=True)
class OffertaStaccata:
    """Come era un'offerta prima di «Non è questo»: ciò che serve a `ripristina_offerta`."""

    id: uuid.UUID
    group_id: uuid.UUID
    product_id: uuid.UUID | None
    confidenza: Decimal | None
    stato: str
    gruppo_rifiutato_id: uuid.UUID | None


async def stacca_offerta(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, offer_id: uuid.UUID
) -> OffertaStaccata | None:
    """«Non è questo»: l'offerta dell'utente perde gruppo e prodotto, ricorda il gruppo tolto
    (`gruppo_rifiutato_id`, mai più candidato) e passa a `rifiutato`. `None` se non è sua o
    non ha un gruppo; altrimenti com'era prima, per «Annulla». Le offerte non toccano il
    magazzino: nessun ricalcolo."""
    async with session_factory() as session, session.begin():
        prima = (
            await session.execute(
                select(
                    Offer.id,
                    Offer.group_id,
                    Offer.product_id,
                    Offer.confidenza,
                    Offer.stato,
                    Offer.gruppo_rifiutato_id,
                )
                .where(Offer.id == offer_id, Offer.user_id == user_id, Offer.group_id.is_not(None))
                .with_for_update()
            )
        ).one_or_none()
        if prima is None:
            return None
        await session.execute(
            update(Offer)
            .where(Offer.id == offer_id, Offer.user_id == user_id)
            .values(
                gruppo_rifiutato_id=Offer.group_id,
                group_id=None,
                product_id=None,
                confidenza=None,
                stato=StatoProvenienza.RIFIUTATO.value,
            )
        )
    return OffertaStaccata(*prima)


async def ripristina_offerta(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, staccata: OffertaStaccata
) -> bool:
    """«Annulla» dopo «Non è questo» (rifiniture 09b, ADR 0029 precisazione 9/12): gruppo,
    prodotto, confidenza, stato e gruppo rifiutato tornano com'erano. Solo se l'offerta è ancora
    staccata da quel gruppo (nessun abbinamento nel frattempo); `True` se ha scritto."""
    async with session_factory() as session, session.begin():
        riga = await session.execute(
            update(Offer)
            .where(
                Offer.id == staccata.id,
                Offer.user_id == user_id,
                Offer.group_id.is_(None),
                Offer.stato == StatoProvenienza.RIFIUTATO.value,
                Offer.gruppo_rifiutato_id == staccata.group_id,
            )
            .values(
                group_id=staccata.group_id,
                product_id=staccata.product_id,
                confidenza=staccata.confidenza,
                stato=staccata.stato,
                gruppo_rifiutato_id=staccata.gruppo_rifiutato_id,
            )
            .returning(Offer.id)
        )
        return riga.scalar_one_or_none() is not None
