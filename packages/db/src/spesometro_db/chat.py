"""Letture e memoria della chat (ADR 0031). Solo lettura dei dati dell'utente; le sole scritture
sono le conversazioni e i messaggi della chat.

Ogni funzione riceve `user_id` da chi chiama (dalla sessione, mai dal modello) e filtra su di
lui. Le letture riusano quelle delle pagine: righe valide del magazzino (`righe_valide`), prezzi
di riferimento (`prezzi_pagati`), voci del magazzino (`voci_magazzino`), offerte con verdetto
(`offerte_con_verdetto`); qui solo quello che manca (gruppi cercati per testo, offerte simili
a trigrammi, ricerca vettoriale) e le aggregazioni per il modello.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from spesometro_core import Catena, RuoloChat, TipoDurata, UnitaBase
from spesometro_core.magazzino import ORIZZONTE_LISTA_GIORNI, StatoScorta, scorta
from spesometro_core.verdetto import Misura
from sqlalchemy import Float, bindparam, cast, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.base import DIMENSIONI_EMBEDDING, VettoreEmbedding
from spesometro_db.embedding import non_scaduta
from spesometro_db.lista import prezzi_pagati
from spesometro_db.magazzino import RigaValida, righe_valide, voci_magazzino
from spesometro_db.models import ChatConversation, ChatMessage, Flyer, Offer, Product, ProductGroup

# Somiglianza minima (`word_similarity` di `pg_trgm`) come la ricerca della revisione: sotto,
# solo i nomi che contengono il testo cercato.
SOGLIA_TESTO = 0.5


def _somiglianza(testo: str, colonna: Any) -> Any:
    # `pg_trgm` sta nello schema `extensions` (ADR 0014, punto 19).
    return func.extensions.word_similarity(testo, colonna, type_=Float)


def _simile(testo: str, colonna: Any) -> Any:
    somiglia = _somiglianza(testo, colonna) >= SOGLIA_TESTO
    return colonna.icontains(testo, autoescape=True) | somiglia


# --- Acquisti ---------------------------------------------------------------------------------


async def gruppi_cercati(
    session: AsyncSession, *, user_id: uuid.UUID, testo: str
) -> dict[uuid.UUID, str]:
    """I gruppi dell'utente il cui nome, o il nome di un loro prodotto, contiene `testo` o gli
    somiglia a trigrammi (come il matching e la revisione)."""
    cercato = testo.strip()
    if not cercato:
        return {}
    per_gruppo = select(ProductGroup.id, ProductGroup.nome).where(
        ProductGroup.user_id == user_id, _simile(cercato, ProductGroup.nome)
    )
    per_prodotto = (
        select(ProductGroup.id, ProductGroup.nome)
        .join(
            Product,
            (Product.user_id == ProductGroup.user_id) & (Product.group_id == ProductGroup.id),
        )
        .where(ProductGroup.user_id == user_id, _simile(cercato, Product.nome))
    )
    righe = await session.execute(per_gruppo.union(per_prodotto))
    return {r.id: r.nome for r in righe}


@dataclass(frozen=True, slots=True)
class PrezzoPerCatena:
    catena: Catena
    prezzo_medio_per_unita: Decimal
    scontrini: int
    ultimo: date


@dataclass(frozen=True, slots=True)
class AcquistiDelGruppo:
    group_id: uuid.UUID
    gruppo: str
    unita_base: UnitaBase
    spesa_totale: Decimal
    quantita_totale: Decimal  # in `unità_base`
    prezzo_medio_per_unita: Decimal
    # Prezzo di riferimento (ADR 0006, 0024) per misura del prezzo pagato, solo quelli noti.
    prezzi_di_riferimento: dict[Misura, Decimal]
    per_catena: tuple[PrezzoPerCatena, ...]
    scontrini: int
    primo: date
    ultimo: date


@dataclass(frozen=True, slots=True)
class EsitoAcquisti:
    gruppi_trovati: int  # gruppi col testo cercato, anche senza acquisti nel periodo
    gruppi: tuple[AcquistiDelGruppo, ...]  # con acquisti nel periodo, per spesa decrescente
    scontrini: int  # scontrini distinti nel periodo, di tutti i gruppi
    dal: date | None
    al: date | None


def _arrotonda(valore: Decimal, cifre: str = "0.01") -> Decimal:
    return valore.quantize(Decimal(cifre))


def aggrega_acquisti(
    righe: Iterable[RigaValida],
    nomi: dict[uuid.UUID, str],
    unita: dict[uuid.UUID, UnitaBase],
    riferimenti: dict[uuid.UUID, dict[Misura, Decimal | None]],
) -> tuple[AcquistiDelGruppo, ...]:
    """Le righe già filtrate per gruppo, periodo e catena, aggregate per gruppo. Pura."""
    per_gruppo: defaultdict[uuid.UUID, list[RigaValida]] = defaultdict(list)
    for r in righe:
        per_gruppo[r.group_id].append(r)
    risultato = []
    for group_id, del_gruppo in per_gruppo.items():
        spesa = sum((r.spesa for r in del_gruppo), Decimal(0))
        quantita = sum((r.quantita_in_unita_base for r in del_gruppo), Decimal(0))
        per_catena: defaultdict[Catena, list[RigaValida]] = defaultdict(list)
        for r in del_gruppo:
            per_catena[r.catena].append(r)
        risultato.append(
            AcquistiDelGruppo(
                group_id=group_id,
                gruppo=nomi[group_id],
                unita_base=unita[group_id],
                spesa_totale=_arrotonda(spesa),
                quantita_totale=_arrotonda(quantita, "0.001"),
                prezzo_medio_per_unita=_arrotonda(spesa / quantita),
                prezzi_di_riferimento={
                    m: _arrotonda(p)
                    for m, p in riferimenti.get(group_id, {}).items()
                    if p is not None
                },
                per_catena=tuple(
                    PrezzoPerCatena(
                        catena,
                        _arrotonda(
                            sum((r.spesa for r in rr), Decimal(0))
                            / sum((r.quantita_in_unita_base for r in rr), Decimal(0))
                        ),
                        len({r.receipt_id for r in rr}),
                        max(r.data_ora.date() for r in rr),
                    )
                    for catena, rr in sorted(per_catena.items())
                ),
                scontrini=len({r.receipt_id for r in del_gruppo}),
                primo=min(r.data_ora.date() for r in del_gruppo),
                ultimo=max(r.data_ora.date() for r in del_gruppo),
            )
        )
    return tuple(sorted(risultato, key=lambda a: (-a.spesa_totale, a.gruppo)))


async def acquisti(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    testo: str,
    da: date,
    a: date,
    catena: Catena | None = None,
) -> EsitoAcquisti:
    """Acquisti dagli scontrini confermati dei gruppi cercati con `testo`, dal giorno `da` al
    giorno `a` compresi, eventualmente di una sola catena.

    Le righe sono quelle del magazzino (`righe_valide`): abbinate a un prodotto con gruppo, non
    «non prodotto», non resi, con una quantità in `unità_base`. Nessuna riga grezza né
    `estrazione_grezza` esce da qui.
    """
    nomi = await gruppi_cercati(session, user_id=user_id, testo=testo)
    if not nomi:
        return EsitoAcquisti(0, (), 0, None, None)
    righe = [
        r
        for r in await righe_valide(session, user_id=user_id)
        if r.group_id in nomi
        and da <= r.data_ora.date() <= a
        and (catena is None or r.catena is catena)
    ]
    gruppi = {r.group_id for r in righe}
    unita = {
        r.id: UnitaBase(r.unita_base)
        for r in await session.execute(
            select(ProductGroup.id, ProductGroup.unita_base).where(
                ProductGroup.user_id == user_id, ProductGroup.id.in_(gruppi)
            )
        )
    }
    prezzi = await prezzi_pagati(session, user_id=user_id, gruppi=gruppi)
    aggregati = aggrega_acquisti(righe, nomi, unita, prezzi.riferimenti)
    giorni = [r.data_ora.date() for r in righe]
    return EsitoAcquisti(
        gruppi_trovati=len(nomi),
        gruppi=aggregati,
        scontrini=len({r.receipt_id for r in righe}),
        dal=min(giorni, default=None),
        al=max(giorni, default=None),
    )


# --- Offerte ----------------------------------------------------------------------------------


async def offerte_simili(
    session: AsyncSession, *, user_id: uuid.UUID, testo: str, ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """Tra le offerte `ids` dell'utente, quelle il cui testo, marca o gruppo abbinato contiene
    `testo` o gli somiglia a trigrammi."""
    ids = list(ids)
    cercato = testo.strip()
    if not ids or not cercato:
        return set(ids) if not cercato else set()
    righe = await session.scalars(
        select(Offer.id)
        .outerjoin(
            ProductGroup,
            (ProductGroup.user_id == Offer.user_id) & (ProductGroup.id == Offer.group_id),
        )
        .where(
            Offer.user_id == user_id,
            Offer.id.in_(ids),
            _simile(cercato, Offer.testo_grezzo)
            | _simile(cercato, func.coalesce(Offer.marca, ""))
            | _simile(cercato, func.coalesce(ProductGroup.nome, "")),
        )
    )
    return set(righe)


def _distanza(vettore: Sequence[float]) -> Any:
    """Distanza coseno di pgvector, con l'operatore qualificato dallo schema `extensions`."""
    tipo = VettoreEmbedding(DIMENSIONI_EMBEDDING)
    cercato = cast(bindparam("vettore_cercato", list(vettore), type_=tipo), tipo)
    return Offer.embedding.op("OPERATOR(extensions.<=>)", return_type=Float)(cercato)


async def offerte_vicine(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    vettore: Sequence[float],
    oggi: date,
    solo_valide: bool,
    limite: int,
    catena: Catena | None = None,
) -> list[tuple[uuid.UUID, float]]:
    """Le `limite` offerte dell'utente con embedding più vicine a `vettore` (distanza coseno,
    scansione esatta: nessun indice, ADR 0010): valide `oggi`, o con `solo_valide` falso anche le
    future, mai le scadute (non hanno più l'embedding, S5-17); solo di `catena` se data."""
    distanza = _distanza(vettore).label("distanza")
    query = select(Offer.id, distanza).where(
        Offer.user_id == user_id, Offer.embedding.is_not(None), non_scaduta(oggi)
    )
    if solo_valide:
        query = query.where(Offer.validita_da <= oggi, Offer.validita_a >= oggi)
    if catena is not None:
        query = query.join(Flyer, Flyer.id == Offer.flyer_id).where(Flyer.catena == catena.value)
    righe = await session.execute(query.order_by(distanza, Offer.id).limit(limite))
    return [(r.id, float(r.distanza)) for r in righe]


# --- Magazzino --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VoceMagazzinoChat:
    gruppo: str
    unita_base: UnitaBase
    livello: int
    livello_confidenza: str
    quantita_stimata: Decimal | None  # in `unità_base`, solo ai livelli 1 e 2
    giorni_alla_fine: int | None  # 0 se già finito; None se non stimabile
    probabilmente_finito: bool
    scadenza: date | None  # inserita a mano, gruppi `scadenza_reale`


async def magazzino_per_chat(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    oggi: date,
    solo_in_esaurimento: bool,
    testo: str | None = None,
) -> list[VoceMagazzinoChat]:
    """Le voci del magazzino (le stesse di `/magazzino`, `voci_magazzino` + `scorta` a `oggi`),
    le più vicine alla fine prima. `solo_in_esaurimento`: finite o che finiscono entro
    `ORIZZONTE_LISTA_GIORNI`. `testo`: filtro sul nome del gruppo."""
    cercato = (testo or "").strip().casefold()
    voci = []
    for voce in await voci_magazzino(session, user_id=user_id):
        if cercato and cercato not in voce.nome_gruppo.casefold():
            continue
        adesso = scorta(voce.stima, voce.tipo_durata, oggi=oggi)
        finito = adesso.stato is StatoScorta.PROBABILMENTE_FINITO
        giorni = None if adesso.fine_stimata is None else max(0, (adesso.fine_stimata - oggi).days)
        if solo_in_esaurimento and not (
            finito or (giorni is not None and giorni <= ORIZZONTE_LISTA_GIORNI)
        ):
            continue
        voci.append(
            VoceMagazzinoChat(
                gruppo=voce.nome_gruppo,
                unita_base=voce.unita_base,
                livello=voce.stima.livello,
                livello_confidenza=voce.stima.livello_confidenza.value,
                quantita_stimata=None
                if adesso.residuo is None
                else _arrotonda(adesso.residuo, "0.01"),
                giorni_alla_fine=giorni,
                probabilmente_finito=finito,
                scadenza=voce.stima.scadenza_reale
                if voce.tipo_durata is TipoDurata.SCADENZA_REALE
                else None,
            )
        )
    return sorted(
        voci,
        key=lambda v: (
            not v.probabilmente_finito,
            v.giorni_alla_fine if v.giorni_alla_fine is not None else 10_000,
            v.gruppo,
        ),
    )


# --- Memoria: conversazione e messaggi --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MessaggioSalvato:
    id: uuid.UUID
    ruolo: RuoloChat
    testo: str
    fonti: list[dict[str, Any]] | None
    errore: bool
    creato_il: datetime
    # Della risposta (rifiniture 05): la riga «modello · costo» sotto la risposta.
    modello: str | None = None
    costo_usd: Decimal | None = None


async def conversazione_aperta(session: AsyncSession, *, user_id: uuid.UUID) -> uuid.UUID | None:
    return await session.scalar(
        select(ChatConversation.id).where(
            ChatConversation.user_id == user_id, ChatConversation.archiviata_il.is_(None)
        )
    )


async def apri_conversazione(session: AsyncSession, *, user_id: uuid.UUID) -> uuid.UUID:
    """La conversazione aperta dell'utente, creata se non c'è. Due richieste concorrenti non ne
    creano due: l'indice unico parziale fa vincere la prima (`ON CONFLICT DO NOTHING`)."""
    esistente = await conversazione_aperta(session, user_id=user_id)
    if esistente is not None:
        return esistente
    await session.execute(
        pg_insert(ChatConversation)
        .values(user_id=user_id)
        .on_conflict_do_nothing(
            index_elements=["user_id"], index_where=ChatConversation.archiviata_il.is_(None)
        )
    )
    aperta = await conversazione_aperta(session, user_id=user_id)
    assert aperta is not None
    return aperta


async def archivia_conversazione(
    session: AsyncSession, *, user_id: uuid.UUID, adesso: datetime
) -> bool:
    """«Nuova conversazione»: archivia quella aperta (se c'è). La prossima domanda ne apre una
    nuova. Le archiviate non si mostrano."""
    archiviata = await session.scalar(
        update(ChatConversation)
        .where(ChatConversation.user_id == user_id, ChatConversation.archiviata_il.is_(None))
        .values(archiviata_il=adesso)
        .returning(ChatConversation.id)
    )
    return archiviata is not None


def _in_ordine() -> tuple[Any, ...]:
    # A parità di istante la domanda prima della risposta ('utente' > 'assistente').
    return (ChatMessage.creato_il, ChatMessage.ruolo.desc(), ChatMessage.id)


async def messaggi_aperti(session: AsyncSession, *, user_id: uuid.UUID) -> list[MessaggioSalvato]:
    """I messaggi della conversazione aperta dell'utente, in ordine; vuota se non c'è."""
    righe = await session.execute(
        select(
            ChatMessage.id,
            ChatMessage.ruolo,
            ChatMessage.testo,
            ChatMessage.fonti,
            ChatMessage.errore,
            ChatMessage.creato_il,
            ChatMessage.modello,
            ChatMessage.costo_usd,
        )
        .join(
            ChatConversation,
            (ChatConversation.user_id == ChatMessage.user_id)
            & (ChatConversation.id == ChatMessage.conversation_id),
        )
        .where(ChatMessage.user_id == user_id, ChatConversation.archiviata_il.is_(None))
        .order_by(*_in_ordine())
    )
    return [
        MessaggioSalvato(
            r.id,
            RuoloChat(r.ruolo),
            r.testo,
            r.fonti,
            r.errore,
            r.creato_il,
            modello=r.modello,
            costo_usd=r.costo_usd,
        )
        for r in righe
    ]


def memoria_per_il_modello(
    messaggi: Sequence[MessaggioSalvato], quanti: int
) -> list[MessaggioSalvato]:
    """Gli ultimi `quanti` messaggi da mandare al modello: senza le risposte d'errore né le
    domande rimaste senza risposta. Pura."""
    tenuti: list[MessaggioSalvato] = []
    for messaggio in messaggi:
        if messaggio.ruolo is RuoloChat.ASSISTENTE and messaggio.errore:
            if tenuti and tenuti[-1].ruolo is RuoloChat.UTENTE:
                tenuti.pop()
            continue
        tenuti.append(messaggio)
    return tenuti[-quanti:] if quanti > 0 else []


@dataclass(frozen=True, slots=True)
class Risposta:
    """La risposta da salvare, con token e costo di tutte le chiamate della domanda."""

    testo: str
    fonti: list[dict[str, Any]] | None
    errore: bool
    token_ingresso: int
    token_uscita: int
    costo_usd: Decimal
    modello: str | None
    creata_il: datetime


async def salva_scambio(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    domanda: str,
    domanda_il: datetime,
    risposta: Risposta,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Domanda (già redatta) e risposta nella transazione di chi chiama; gli id dei due
    messaggi. Token, costo e modello stanno sulla risposta."""
    id_domanda = await session.scalar(
        insert(ChatMessage)
        .values(
            user_id=user_id,
            conversation_id=conversation_id,
            ruolo=RuoloChat.UTENTE.value,
            testo=domanda,
            creato_il=domanda_il,
        )
        .returning(ChatMessage.id)
    )
    id_risposta = await session.scalar(
        insert(ChatMessage)
        .values(
            user_id=user_id,
            conversation_id=conversation_id,
            ruolo=RuoloChat.ASSISTENTE.value,
            testo=risposta.testo,
            fonti=risposta.fonti,
            errore=risposta.errore,
            token_ingresso=risposta.token_ingresso,
            token_uscita=risposta.token_uscita,
            costo_usd=risposta.costo_usd,
            modello=risposta.modello,
            creato_il=max(risposta.creata_il, domanda_il + timedelta(microseconds=1)),
        )
        .returning(ChatMessage.id)
    )
    return id_domanda, id_risposta
