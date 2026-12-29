"""Magazzino nel database: acquisti per gruppo, ricalcolo di `inventory_item` e lettura per le
pagine.

Spec di magazzino-lista («Database») e di magazzino-completo; ADR 0005, 0014, 0022 e 0029. Le
regole sono quelle pure di `spesometro_core.magazzino`; qui solo le query. Le funzioni ricevono
la sessione e lavorano dentro la transazione di chi chiama; ogni query filtra per `user_id` e
nessuna è per gruppo. Le scritture dell'utente (feedback, scadenza, «non lo compro più») stanno
in fondo al modulo, seguite dall'accodamento dei `Job` `ricalcolo_magazzino` (notturno e
«Ricalcola ora», ADR 0029 punto 6).
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Any

from spesometro_core import (
    Catena,
    LivelloConfidenza,
    StatoJob,
    StatoProvenienza,
    TipoDurata,
    TipoFeedback,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.magazzino import (
    Acquisto,
    Feedback,
    GruppoDaStimare,
    RigaAcquistata,
    StatoScorta,
    Stima,
    acquisti_per_giorno,
    feedback_contabili,
    fuori_dalla_lista,
    quantita_in_unita_base,
    sarebbe_il_secondo,
    scorta,
    stima_del_gruppo,
)
from sqlalchemy import delete, exists, func, insert, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert as insert_pg
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.coda import accoda_in_sessione
from spesometro_db.models import (
    InventoryFeedback,
    InventoryItem,
    Job,
    Product,
    ProductGroup,
    Receipt,
    ReceiptLine,
    User,
)


async def acquisti_dei_gruppi(
    session: AsyncSession, *, user_id: uuid.UUID
) -> dict[uuid.UUID, tuple[Acquisto, ...]]:
    """Per ogni gruppo dell'utente con almeno una riga valida, gli acquisti per giorno in
    `unità_base` del gruppo (`acquisti_per_giorno`).

    Una sola query su righe, scontrini, prodotti e gruppi dell'utente (`_righe_valide`).
    """
    return {
        group_id: _acquisti(righe)
        for group_id, righe in _per_gruppo(await _righe_valide(session, user_id=user_id)).items()
    }


@dataclass(frozen=True, slots=True)
class _RigaValida:
    """Una riga che conta negli acquisti del suo gruppo, con scontrino e prodotto."""

    group_id: uuid.UUID
    receipt_id: uuid.UUID
    data_ora: datetime
    catena: Catena
    product_id: uuid.UUID
    nome_prodotto: str
    marca: str | None
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    unita_di_vendita: UnitaDiVendita
    quantita: Decimal  # `ReceiptLine.quantita`: pezzi, o kg a peso variabile
    quantita_in_unita_base: Decimal  # > 0, in `unità_base` del gruppo
    prodotto_non_rivisto: bool  # `auto`, o formato stimato
    spesa: Decimal = Decimal(0)  # prezzo della riga meno lo sconto (per la chat, ADR 0031)


RigaValida = _RigaValida


def _per_gruppo(righe: Iterable[_RigaValida]) -> dict[uuid.UUID, list[_RigaValida]]:
    per_gruppo: defaultdict[uuid.UUID, list[_RigaValida]] = defaultdict(list)
    for r in righe:
        per_gruppo[r.group_id].append(r)
    return per_gruppo


def _acquisti(righe: Iterable[_RigaValida]) -> tuple[Acquisto, ...]:
    return acquisti_per_giorno((r.data_ora.date(), r.quantita_in_unita_base) for r in righe)


async def righe_valide(session: AsyncSession, *, user_id: uuid.UUID) -> list[RigaValida]:
    """Le righe che contano negli acquisti, coi loro scontrini e prodotti (`_righe_valide`):
    le stesse del magazzino, per le letture della chat."""
    return await _righe_valide(session, user_id=user_id)


async def _righe_valide(session: AsyncSession, *, user_id: uuid.UUID) -> list[_RigaValida]:
    """Le righe valide dell'utente (spec, «Quantità di una riga in `unità_base`»), di tutti i
    gruppi, in una sola query su righe, scontrini, prodotti e gruppi.

    Il join esclude le righe senza prodotto e i prodotti senza gruppo; il filtro, le righe «non
    prodotto» e i resi. Le righe che non si portano in `unità_base` (formato mancante o
    incompatibile) le scarta `quantita_in_unita_base`. Il giorno di un acquisto è la data di
    `receipt.data_ora`.

    Un reso è una riga con `quantita` positiva e `prezzo` negativo, abbinata come un prodotto:
    non è un acquisto e non può essere l'ultimo acquisto (revisione di magazzino-lista). Limite:
    il reso non toglie nulla all'acquisto originale, che resta con la quantità comprata.
    """
    righe = await session.execute(
        select(
            ProductGroup.id.label("group_id"),
            Receipt.id.label("receipt_id"),
            Receipt.data_ora,
            Receipt.catena,
            Product.id.label("product_id"),
            Product.nome,
            Product.marca,
            Product.dimensione_originale_quantita,
            Product.dimensione_originale_unita,
            Product.stato,
            Product.dimensione_stimata,
            ReceiptLine.quantita,
            ReceiptLine.prezzo,
            ReceiptLine.sconto,
            Product.unita_di_vendita,
            Product.dimensione_base,
            Product.unita_base.label("unita_base_prodotto"),
            ProductGroup.unita_base.label("unita_base_gruppo"),
        )
        .select_from(ReceiptLine)
        .join(
            Receipt,
            (Receipt.user_id == ReceiptLine.user_id) & (Receipt.id == ReceiptLine.receipt_id),
        )
        .join(
            Product,
            (Product.user_id == ReceiptLine.user_id) & (Product.id == ReceiptLine.product_id),
        )
        .join(
            ProductGroup,
            (ProductGroup.user_id == Product.user_id) & (ProductGroup.id == Product.group_id),
        )
        .where(
            ReceiptLine.user_id == user_id,
            ReceiptLine.non_prodotto.is_(False),
            ReceiptLine.prezzo >= 0,
        )
    )
    valide = []
    for r in righe:
        unita_di_vendita = UnitaDiVendita(r.unita_di_vendita)
        quantita = quantita_in_unita_base(
            RigaAcquistata(
                quantita=r.quantita,
                unita_di_vendita=unita_di_vendita,
                dimensione_base=r.dimensione_base,
                unita_base_prodotto=(
                    None if r.unita_base_prodotto is None else UnitaBase(r.unita_base_prodotto)
                ),
                unita_base_gruppo=UnitaBase(r.unita_base_gruppo),
            )
        )
        if quantita is not None:
            valide.append(
                _RigaValida(
                    group_id=r.group_id,
                    receipt_id=r.receipt_id,
                    data_ora=r.data_ora,
                    catena=Catena(r.catena),
                    product_id=r.product_id,
                    nome_prodotto=r.nome,
                    marca=r.marca,
                    dimensione_originale_quantita=r.dimensione_originale_quantita,
                    dimensione_originale_unita=r.dimensione_originale_unita,
                    unita_di_vendita=unita_di_vendita,
                    quantita=r.quantita,
                    quantita_in_unita_base=quantita,
                    prodotto_non_rivisto=(
                        r.stato == StatoProvenienza.AUTO.value or r.dimensione_stimata
                    ),
                    spesa=r.prezzo - r.sconto,
                )
            )
    return valide


async def feedback_dei_gruppi(
    session: AsyncSession, *, user_id: uuid.UUID
) -> dict[uuid.UUID, tuple[Feedback, ...]]:
    """I feedback dell'utente per gruppo (`inventory_feedback`), in una sola query, in ordine di
    giorno e, nello stesso giorno, di inserimento: l'ordine che le regole pure si aspettano."""
    righe = await session.execute(
        select(InventoryFeedback.group_id, InventoryFeedback.giorno, InventoryFeedback.tipo)
        .where(InventoryFeedback.user_id == user_id)
        .order_by(InventoryFeedback.giorno, InventoryFeedback.creato_il, InventoryFeedback.id)
    )
    per_gruppo: defaultdict[uuid.UUID, list[Feedback]] = defaultdict(list)
    for r in righe:
        per_gruppo[r.group_id].append(Feedback(r.giorno, TipoFeedback(r.tipo)))
    return {g: tuple(f) for g, f in per_gruppo.items()}


# Scale delle colonne di `inventory_item`: `quantita_ultimo_acquisto` `numeric(10,3)`,
# `tasso_consumo` `numeric(10,4)`.
_SCALA_QUANTITA = Decimal("0.001")
_SCALA_TASSO = Decimal("0.0001")
_COLONNE_DELLA_STIMA = (
    "data_ultimo_acquisto",
    "quantita_ultimo_acquisto",
    "tasso_consumo",
    "durata_stimata_giorni",
    "livello",
    "livello_confidenza",
    "finito_il",
    "in_casa_fino_al",
)
# Scritte dal ricalcolo ma non lette per ricostruire la `Stima`: la scadenza (conservata o
# azzerata) e «probabilmente finito» a `oggi`.
_COLONNE_DEL_RICALCOLO = (*_COLONNE_DELLA_STIMA, "scadenza_reale", "probabilmente_finito")


def _colonne(nomi: Iterable[str]) -> list[Any]:
    return [getattr(InventoryItem, colonna) for colonna in nomi]


def _alla_scala(valore: Decimal, scala: Decimal) -> Decimal:
    """`valore` (positivo) arrotondato come lo arrotonda Postgres (metà lontano da zero); mai 0:
    un consumo o un acquisto più piccolo della scala resta il più piccolo valore positivo."""
    return max(valore.quantize(scala, rounding=ROUND_HALF_UP), scala)


def _valori_della_stima(
    stima: Stima, tipo_durata: TipoDurata, *, scadenza_reale: date | None, oggi: date
) -> dict[str, Any]:
    """Le colonne di `inventory_item` scritte dal ricalcolo, alle scale delle colonne.

    `probabilmente_finito` è lo stato di `scorta` a `oggi` sulla stima alle scale delle colonne,
    la stessa che `voci_magazzino` ricostruisce: pagina e colonna non si contraddicono.
    `scadenza_reale` è quella da scrivere (conservata o azzerata da chi chiama), anche se la
    stima la ignora (gruppo non più `scadenza_reale`).
    """
    salvata = replace(
        stima,
        quantita_ultimo_acquisto=_alla_scala(stima.quantita_ultimo_acquisto, _SCALA_QUANTITA),
        tasso_consumo=(
            None if stima.tasso_consumo is None else _alla_scala(stima.tasso_consumo, _SCALA_TASSO)
        ),
    )
    return {
        "data_ultimo_acquisto": salvata.data_ultimo_acquisto,
        "quantita_ultimo_acquisto": salvata.quantita_ultimo_acquisto,
        "tasso_consumo": salvata.tasso_consumo,
        "durata_stimata_giorni": salvata.durata_stimata_giorni,
        "livello": salvata.livello,
        "livello_confidenza": salvata.livello_confidenza.value,
        "finito_il": salvata.finito_il,
        "in_casa_fino_al": salvata.in_casa_fino_al,
        "scadenza_reale": scadenza_reale,
        "probabilmente_finito": (
            scorta(salvata, tipo_durata, oggi=oggi).stato is StatoScorta.PROBABILMENTE_FINITO
        ),
    }


# Classe del lock di transazione del ricalcolo (primo argomento di `pg_advisory_xact_lock`):
# tiene questo lock separato da altri lock consultivi con chiavi a 32 bit. «MAGA» in ASCII.
CLASSE_LOCK_RICALCOLO = 0x4D41_4741


def chiave_lock_ricalcolo(user_id: uuid.UUID) -> int:
    """Secondo argomento di `pg_advisory_xact_lock`: i primi 4 byte dell'`user_id`, come
    intero a 32 bit con segno. Stabile tra processi e riavvii (non `hash()`); due utenti con la
    stessa chiave si metterebbero solo in fila."""
    return int.from_bytes(user_id.bytes[:4], "big", signed=True)


async def _lock_di_transazione(session: AsyncSession, classe: int, chiave: int) -> None:
    """`pg_advisory_xact_lock(classe, chiave)`: si libera al commit o al rollback."""
    await session.execute(select(func.pg_advisory_xact_lock(classe, chiave)))


async def _lock_del_magazzino(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Il lock di transazione del magazzino dell'utente; si libera al commit o al rollback."""
    await _lock_di_transazione(session, CLASSE_LOCK_RICALCOLO, chiave_lock_ricalcolo(user_id))


async def ricalcola_magazzino(session: AsyncSession, *, user_id: uuid.UUID, oggi: date) -> None:
    """Allinea `inventory_item` ad acquisti e feedback dell'utente: una riga per gruppo
    comprato, con la stima di `stima_del_gruppo` e «probabilmente finito» il giorno `oggi`
    (giorno italiano, passato da chi chiama).

    Prima istruzione: il lock di transazione dell'utente (`pg_advisory_xact_lock`), così due
    ricalcoli dello stesso utente si mettono in fila e il secondo legge quanto ha scritto il
    primo, invece di sovrascriverlo con una lettura vecchia. Lo prende anche `imposta_scadenza`,
    perché il ricalcolo riscrive la scadenza che ha letto. Si libera al commit o al rollback.

    La scadenza inserita a mano vale per l'ultimo acquisto (ADR 0029, punto 4): resta finché
    `data_ultimo_acquisto` non cambia, poi diventa NULL e la stima si calcola senza.

    Upsert su (`user_id`, `group_id`) delle sole righe nuove o con valori cambiati, confrontati
    alle scale delle colonne: rieseguita senza cambi (né di acquisti, né di feedback, né di
    giorno che sposti «probabilmente finito») non scrive nulla. Le righe dei gruppi senza più
    acquisti si eliminano. Il lock, quattro letture (`inventory_item`, acquisti, gruppi,
    feedback) e al più due scritture, qualunque sia il numero dei gruppi.
    """
    await _lock_del_magazzino(session, user_id)
    attuali = {
        r.group_id: {colonna: getattr(r, colonna) for colonna in _COLONNE_DEL_RICALCOLO}
        for r in await session.execute(
            select(InventoryItem.group_id, *_colonne(_COLONNE_DEL_RICALCOLO)).where(
                InventoryItem.user_id == user_id
            )
        )
    }
    stime = await _stime_dei_gruppi(session, user_id=user_id, oggi=oggi, attuali=attuali)
    senza_acquisti = attuali.keys() - stime.keys()
    if senza_acquisti:
        await session.execute(
            delete(InventoryItem).where(
                InventoryItem.user_id == user_id, InventoryItem.group_id.in_(senza_acquisti)
            )
        )
    voci = [
        {"user_id": user_id, "group_id": group_id, **valori}
        for group_id, valori in stime.items()
        if attuali.get(group_id) != valori
    ]
    if voci:
        inserisci = insert_pg(InventoryItem).values(voci)
        await session.execute(
            inserisci.on_conflict_do_update(
                index_elements=[InventoryItem.user_id, InventoryItem.group_id],
                set_={colonna: inserisci.excluded[colonna] for colonna in _COLONNE_DEL_RICALCOLO},
            )
        )


async def _stime_dei_gruppi(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    oggi: date,
    attuali: dict[uuid.UUID, dict[str, Any]],
) -> dict[uuid.UUID, dict[str, Any]]:
    """Per ogni gruppo dell'utente con acquisti, i valori della sua stima per `inventory_item`.

    La scadenza di `attuali` si conserva se l'ultimo acquisto è lo stesso, altrimenti si azzera.
    """
    acquisti = await acquisti_dei_gruppi(session, user_id=user_id)
    if not acquisti:
        return {}
    gruppi = await session.execute(
        select(
            ProductGroup.id,
            ProductGroup.tipo_durata,
            ProductGroup.durata_tipica_giorni,
            ProductGroup.categoria,
        ).where(ProductGroup.user_id == user_id, ProductGroup.id.in_(list(acquisti)))
    )
    feedback = await feedback_dei_gruppi(session, user_id=user_id)
    stime = {}
    for g in gruppi:
        tipo_durata = TipoDurata(g.tipo_durata)
        attuale = attuali.get(g.id)
        scadenza = None
        if attuale is not None and attuale["data_ultimo_acquisto"] == acquisti[g.id][-1].giorno:
            scadenza = attuale["scadenza_reale"]
        stima = stima_del_gruppo(
            GruppoDaStimare(tipo_durata, g.durata_tipica_giorni, g.categoria),
            acquisti[g.id],
            feedback.get(g.id, ()),
            scadenza_reale=scadenza,
        )
        if stima is not None:
            stime[g.id] = _valori_della_stima(
                stima, tipo_durata, scadenza_reale=scadenza, oggi=oggi
            )
    return stime


@dataclass(frozen=True, slots=True)
class UltimoAcquisto:
    """Promemoria del prodotto comprato l'ultima volta (user story 6; decisione 6 del 3/12)."""

    catena: Catena
    nome_prodotto: str
    marca: str | None
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    unita_di_vendita: UnitaDiVendita
    # Le quantità delle righe di quel prodotto in quello scontrino: pezzi, o kg a peso variabile.
    quantita: Decimal


@dataclass(frozen=True, slots=True)
class VoceMagazzino:
    """Un gruppo con `InventoryItem`, con quanto serve alle pagine `/magazzino` e `/lista`."""

    group_id: uuid.UUID
    nome_gruppo: str
    unita_base: UnitaBase
    tipo_durata: TipoDurata
    stima: Stima  # ricostruita dalle colonne di `inventory_item`
    # Acquisti del gruppo (giorni distinti): con il livello, per `stima_provvisoria`.
    numero_acquisti: int
    ultimo_acquisto: UltimoAcquisto
    non_rivisto: bool
    # Feedback contabili (`feedback_contabili`): con livello e acquisti, per `stima_provvisoria`.
    numero_feedback: int = 0
    # Un nuovo «Ne ho ancora» sarebbe il secondo di seguito: il pulsante apre il dialogo «Non ti
    # serve o non lo vuoi più?» (`sarebbe_il_secondo`).
    prossimo_e_il_secondo: bool = False
    # «Non lo compro più» senza acquisti dopo (`fuori_dalla_lista`): fuori dalla lista, anche
    # dalla scorta extra.
    non_lo_compri_piu: bool = False


async def voci_magazzino(session: AsyncSession, *, user_id: uuid.UUID) -> list[VoceMagazzino]:
    """Gli `InventoryItem` dell'utente col loro gruppo, l'ultimo acquisto, il segno «non
    rivisto» e quanto serve dei feedback, in ordine qualunque (lo decidono le pagine).

    Tre query, qualunque sia il numero dei gruppi: le righe valide (`_righe_valide`),
    `inventory_item` col gruppo e i feedback (`feedback_dei_gruppi`). Un `InventoryItem` senza
    righe valide (rimasto da un ricalcolo fallito) non si restituisce: il prossimo ricalcolo lo
    elimina. «Non rivisto» si legge dai prodotti al momento, non da `inventory_item`: dopo una
    conferma cambia senza ricalcolo; lo stesso per «non lo compri più», dal gruppo.
    """
    righe_per_gruppo = _per_gruppo(await _righe_valide(session, user_id=user_id))
    if not righe_per_gruppo:
        return []
    voci = await session.execute(
        select(
            InventoryItem.group_id,
            ProductGroup.nome,
            ProductGroup.unita_base,
            ProductGroup.tipo_durata,
            ProductGroup.non_lo_compro_piu_dal,
            InventoryItem.scadenza_reale,
            *_colonne(_COLONNE_DELLA_STIMA),
        )
        .join(
            ProductGroup,
            (ProductGroup.user_id == InventoryItem.user_id)
            & (ProductGroup.id == InventoryItem.group_id),
        )
        .where(
            InventoryItem.user_id == user_id,
            InventoryItem.group_id.in_(list(righe_per_gruppo)),
            # Sempre scritte dal ricalcolo; nullable solo nello schema.
            InventoryItem.data_ultimo_acquisto.is_not(None),
            InventoryItem.quantita_ultimo_acquisto.is_not(None),
        )
    )
    feedback = await feedback_dei_gruppi(session, user_id=user_id)
    risultato = []
    for v in voci:
        acquisti = _acquisti(righe_per_gruppo[v.group_id])
        del_gruppo = feedback.get(v.group_id, ())
        risultato.append(
            VoceMagazzino(
                group_id=v.group_id,
                nome_gruppo=v.nome,
                unita_base=UnitaBase(v.unita_base),
                tipo_durata=TipoDurata(v.tipo_durata),
                stima=Stima(
                    livello=v.livello,
                    livello_confidenza=LivelloConfidenza(v.livello_confidenza),
                    data_ultimo_acquisto=v.data_ultimo_acquisto,
                    quantita_ultimo_acquisto=v.quantita_ultimo_acquisto,
                    tasso_consumo=v.tasso_consumo,
                    durata_stimata_giorni=v.durata_stimata_giorni,
                    finito_il=v.finito_il,
                    in_casa_fino_al=v.in_casa_fino_al,
                    scadenza_reale=v.scadenza_reale,
                ),
                numero_acquisti=len(acquisti),
                ultimo_acquisto=_ultimo_acquisto(righe_per_gruppo[v.group_id]),
                # Solo i prodotti, non gli alias (decisione 4 del 3/12).
                non_rivisto=any(r.prodotto_non_rivisto for r in righe_per_gruppo[v.group_id]),
                numero_feedback=len(feedback_contabili(acquisti, del_gruppo)),
                prossimo_e_il_secondo=sarebbe_il_secondo(del_gruppo, v.data_ultimo_acquisto),
                non_lo_compri_piu=fuori_dalla_lista(
                    v.non_lo_compro_piu_dal, v.data_ultimo_acquisto
                ),
            )
        )
    return risultato


def _ultimo_acquisto(righe: Sequence[_RigaValida]) -> UltimoAcquisto:
    """Dallo scontrino più tardo con righe valide del gruppo (`data_ora`, a parità l'id), il
    prodotto con la quantità maggiore in `unità_base` (a parità il nome, poi l'id); la quantità
    è la somma delle sue righe in quello scontrino (decisione 6 del 3/12)."""
    receipt_id = max(righe, key=lambda r: (r.data_ora, r.receipt_id)).receipt_id
    per_prodotto: defaultdict[uuid.UUID, list[_RigaValida]] = defaultdict(list)
    for r in righe:
        if r.receipt_id == receipt_id:
            per_prodotto[r.product_id].append(r)
    del_prodotto = min(
        per_prodotto.values(),
        key=lambda rr: (
            -sum(r.quantita_in_unita_base for r in rr),
            rr[0].nome_prodotto,
            rr[0].product_id,
        ),
    )
    r = del_prodotto[0]
    return UltimoAcquisto(
        catena=r.catena,
        nome_prodotto=r.nome_prodotto,
        marca=r.marca,
        dimensione_originale_quantita=r.dimensione_originale_quantita,
        dimensione_originale_unita=r.dimensione_originale_unita,
        unita_di_vendita=r.unita_di_vendita,
        quantita=sum((r.quantita for r in del_prodotto), Decimal(0)),
    )


# --- Scritture dell'utente: feedback, scadenza, «non lo compro più» (ADR 0029) -------------


async def _gruppo_dell_utente(
    session: AsyncSession, *, user_id: uuid.UUID, group_id: uuid.UUID
) -> bool:
    trovato = await session.scalar(
        select(ProductGroup.id).where(ProductGroup.user_id == user_id, ProductGroup.id == group_id)
    )
    return trovato is not None


async def segna_feedback(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    tipo: TipoFeedback,
    oggi: date,
) -> bool:
    """Salva «Ne ho ancora» o «È finito» sul gruppo, col giorno `oggi` (italiano); False se il
    gruppo non è dell'utente. Il magazzino non cambia finché chi chiama non ricalcola."""
    return (
        await registra_feedback(session, user_id=user_id, group_id=group_id, tipo=tipo, oggi=oggi)
        is not None
    )


async def registra_feedback(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    tipo: TipoFeedback,
    oggi: date,
) -> uuid.UUID | None:
    """Come `segna_feedback`, ma restituisce l'id del feedback (per «Annulla», rifiniture 09b);
    `None` se il gruppo non è dell'utente."""
    if not await _gruppo_dell_utente(session, user_id=user_id, group_id=group_id):
        return None
    return await session.scalar(
        insert(InventoryFeedback)
        .values(user_id=user_id, group_id=group_id, giorno=oggi, tipo=tipo.value)
        .returning(InventoryFeedback.id)
    )


async def annulla_feedback(
    session: AsyncSession, *, user_id: uuid.UUID, feedback_id: uuid.UUID
) -> bool:
    """«Annulla» dopo «È finito» (rifiniture 09b, ADR 0029 precisazione 9/12): cancella il
    feedback appena scritto, solo se è dell'utente. Chi chiama poi ricalcola."""
    cancellato = await session.execute(
        delete(InventoryFeedback)
        .where(InventoryFeedback.id == feedback_id, InventoryFeedback.user_id == user_id)
        .returning(InventoryFeedback.id)
    )
    return cancellato.scalar_one_or_none() is not None


class EsitoScadenza(StrEnum):
    """Esito di `imposta_scadenza`."""

    SALVATA = "salvata"  # scritta, o tolta con `None`
    GRUPPO_SCONOSCIUTO = "gruppo_sconosciuto"  # non è un gruppo dell'utente
    NON_A_SCADENZA = "non_a_scadenza"  # il gruppo non è `scadenza_reale`
    SENZA_ACQUISTI = "senza_acquisti"  # nessun `inventory_item`: nessun ultimo acquisto
    PRIMA_DELL_ACQUISTO = "prima_dell_acquisto"  # la data precede l'ultimo acquisto


async def imposta_scadenza(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    scadenza: date | None,
) -> EsitoScadenza:
    """Scrive la scadenza dell'ultimo acquisto del gruppo (`inventory_item.scadenza_reale`, ADR
    0029 punto 4); `None` la toglie. Solo per i gruppi `scadenza_reale` con un `inventory_item`;
    una data prima di `data_ultimo_acquisto` è di una confezione vecchia e si rifiuta.

    Prende il lock del ricalcolo dell'utente: un ricalcolo in corso, che riscrive la scadenza
    letta, non la sovrascrive. Le altre colonne cambiano al prossimo ricalcolo di chi chiama.
    """
    await _lock_del_magazzino(session, user_id)
    riga = (
        await session.execute(
            select(ProductGroup.tipo_durata, InventoryItem.id, InventoryItem.data_ultimo_acquisto)
            .outerjoin(
                InventoryItem,
                (InventoryItem.user_id == ProductGroup.user_id)
                & (InventoryItem.group_id == ProductGroup.id),
            )
            .where(ProductGroup.user_id == user_id, ProductGroup.id == group_id)
        )
    ).one_or_none()
    if riga is None:
        return EsitoScadenza.GRUPPO_SCONOSCIUTO
    if riga.tipo_durata != TipoDurata.SCADENZA_REALE.value:
        return EsitoScadenza.NON_A_SCADENZA
    if riga.id is None or riga.data_ultimo_acquisto is None:
        return EsitoScadenza.SENZA_ACQUISTI
    if scadenza is not None and scadenza < riga.data_ultimo_acquisto:
        return EsitoScadenza.PRIMA_DELL_ACQUISTO
    await session.execute(
        update(InventoryItem)
        .where(InventoryItem.user_id == user_id, InventoryItem.id == riga.id)
        .values(scadenza_reale=scadenza)
    )
    return EsitoScadenza.SALVATA


async def non_lo_compro_piu(
    session: AsyncSession, *, user_id: uuid.UUID, group_id: uuid.UUID, oggi: date
) -> bool:
    """«Non lo compro più» (ADR 0029, punto 5): `product_group.non_lo_compro_piu_dal = oggi`. Il
    gruppo resta fuori dalla lista finché un acquisto non è più recente (`fuori_dalla_lista`).
    False se il gruppo non è dell'utente."""
    scritto = await session.scalar(
        update(ProductGroup)
        .where(ProductGroup.user_id == user_id, ProductGroup.id == group_id)
        .values(non_lo_compro_piu_dal=oggi)
        .returning(ProductGroup.id)
    )
    return scritto is not None


# Il tipo di `Job` del ricalcolo (notturno e «Ricalcola ora»): chi accoda e chi esegue usano
# questo nome. Payload `{"giorno": "AAAA-MM-GG"}`: il giorno italiano per cui è stato accodato.
TIPO_RICALCOLO_MAGAZZINO = "ricalcolo_magazzino"
CHIAVE_GIORNO = "giorno"

# Classe dei lock di transazione dell'accodamento: per utente («Ricalcola ora», «MACO») e per
# giorno (pianificazione notturna, «NOTT»), separate da `CLASSE_LOCK_RICALCOLO`.
CLASSE_LOCK_CODA_RICALCOLO = 0x4D41_434F
CLASSE_LOCK_NOTTURNO = 0x4E4F_5454


# Un `Job` di ricalcolo ancora da fare o in corso: un altro non aggiungerebbe nulla.
_STATI_APERTI = (StatoJob.PENDING.value, StatoJob.RUNNING.value)


def payload_ricalcolo(giorno: date) -> dict[str, Any]:
    """Il payload del `Job` di ricalcolo: solo il giorno, in ISO."""
    return {CHIAVE_GIORNO: giorno.isoformat()}


async def accoda_ricalcolo(session: AsyncSession, *, user_id: uuid.UUID, giorno: date) -> uuid.UUID:
    """Accoda un `Job` `ricalcolo_magazzino` dell'utente col payload di `giorno`, nella
    transazione di chi chiama; restituisce il suo id.

    Se l'utente ha già un `Job` di ricalcolo `pending` o `running` (di qualunque giorno) non ne
    accoda un altro e restituisce l'id di quello: il ricalcolo riallinea tutto il magazzino, un
    secondo non aggiungerebbe nulla. Un lock di transazione per utente mette in fila due
    accodamenti concorrenti (due clic su «Ricalcola ora»): il secondo vede il primo.
    """
    await _lock_di_transazione(session, CLASSE_LOCK_CODA_RICALCOLO, chiave_lock_ricalcolo(user_id))
    esistente = await session.scalar(
        select(Job.id)
        .where(
            Job.user_id == user_id,
            Job.tipo == TIPO_RICALCOLO_MAGAZZINO,
            Job.stato.in_(_STATI_APERTI),
        )
        .order_by(Job.creato_il, Job.id)
        .limit(1)
    )
    if esistente is not None:
        return esistente
    return await accoda_in_sessione(
        session, user_id=user_id, tipo=TIPO_RICALCOLO_MAGAZZINO, payload=payload_ricalcolo(giorno)
    )


async def accoda_ricalcoli_notturni(session: AsyncSession, *, giorno: date) -> int:
    """Il ricalcolo notturno (ADR 0029 punto 6): un `Job` `ricalcolo_magazzino` col payload di
    `giorno` per ogni `app_user` non bloccato che non ne ha già uno con quel giorno (in
    qualunque stato) né un ricalcolo `pending` o `running` di qualunque giorno, nella
    transazione di chi chiama. Restituisce quanti ne ha accodati.

    Idempotente: una seconda chiamata per lo stesso giorno, anche dopo un riavvio, non accoda
    nulla; un utente che il giorno ha già un ricalcolo da «Ricalcola ora», o che ne ha uno
    ancora aperto (per esempio accodato da «Ricalcola ora» prima di mezzanotte), non ne riceve
    un altro: come in `accoda_ricalcolo`, un solo ricalcolo aperto per utente.
    Il lock di transazione del giorno mette in fila due pianificazioni concorrenti. Il lock e un
    solo `INSERT ... SELECT`, qualunque sia il numero degli utenti.
    """
    await _lock_di_transazione(session, CLASSE_LOCK_NOTTURNO, giorno.toordinal())
    gia_coperto = exists().where(
        Job.user_id == User.id,
        Job.tipo == TIPO_RICALCOLO_MAGAZZINO,
        or_(
            Job.payload[CHIAVE_GIORNO].astext == giorno.isoformat(),
            Job.stato.in_(_STATI_APERTI),
        ),
    )
    accodati = await session.scalars(
        insert(Job)
        .from_select(
            ["id", "user_id", "tipo", "payload"],
            select(
                # Un id per riga: il default Python di `Job.id` sarebbe uno per tutte.
                func.gen_random_uuid(),
                User.id,
                literal(TIPO_RICALCOLO_MAGAZZINO),
                literal(payload_ricalcolo(giorno), Job.payload.type),
            ).where(~gia_coperto, User.bloccato_il.is_(None)),
            include_defaults=False,
        )
        .returning(Job.id)
    )
    return len(accodati.all())
