"""Letture per la lista ottimizzata (ADR 0026; spec `lista-ottimizzata`, ticket 03).

Porta a `spesometro_core.lista` quello che serve, filtrato per `user_id`: preferenze ed
esclusioni, giorni di spesa per catena, prezzi pagati per gruppo, catena e misura (dalla vista
`price_observation`, fonte scontrino, senza promo), offerte valide abbinate con gli attributi
per le esclusioni. Le regole stanno in core; qui solo query e conversioni.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from statistics import median

from spesometro_core import (
    Attributo,
    Catena,
    CondizioneOfferta,
    StatoListaSpesa,
    StatoProvenienza,
    TipoDurata,
    TipoEsclusione,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.lista import (
    SCORTA_BUDGET,
    SCORTA_SCONTO_MINIMO,
    Esclusione,
    GruppoPerLista,
    OffertaPerLista,
)
from spesometro_core.magazzino import (
    GruppoDaStimare,
    arrotonda_quantita,
    da_comprare,
    durata_livello_0,
    scorta,
)
from spesometro_core.verdetto import (
    Misura,
    OffertaDaGiudicare,
    Osservazione,
    misura_pagata,
    prezzo_di_riferimento,
)
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.magazzino import VoceMagazzino
from spesometro_db.models import (
    Exclusion,
    Offer,
    Product,
    ProductGroup,
    Receipt,
    ShoppingList,
    User,
)
from spesometro_db.verdetti import PRICE_OBSERVATION
from spesometro_db.volantini import OffertaLetta, offerte_valide


@dataclass(frozen=True, slots=True)
class Preferenze:
    catena_abituale: Catena | None = None
    carte_fedelta: tuple[Catena, ...] = ()
    risparmio_minimo_per_negozio: Decimal = Decimal("5")
    max_negozi: int = 2
    scorta_sconto_minimo: Decimal = SCORTA_SCONTO_MINIMO
    scorta_budget: Decimal = SCORTA_BUDGET
    esclusioni: tuple[Esclusione, ...] = ()


async def leggi_preferenze(session: AsyncSession, *, user_id: uuid.UUID) -> Preferenze:
    """Le preferenze dell'utente con le esclusioni; i default se il profilo manca."""
    utente = await session.get(User, user_id)
    esclusioni = await session.execute(
        select(Exclusion.attributo, Exclusion.tipo)
        .where(Exclusion.user_id == user_id)
        .order_by(Exclusion.attributo)
    )
    escl = tuple(Esclusione(Attributo(a), TipoEsclusione(t)) for a, t in esclusioni)
    if utente is None:
        return Preferenze(esclusioni=escl)
    return Preferenze(
        catena_abituale=None if utente.catena_abituale is None else Catena(utente.catena_abituale),
        carte_fedelta=tuple(Catena(c) for c in utente.carte_fedelta),
        risparmio_minimo_per_negozio=utente.risparmio_minimo_per_negozio,
        max_negozi=utente.max_negozi,
        scorta_sconto_minimo=utente.scorta_sconto_minimo,
        scorta_budget=utente.scorta_budget,
        esclusioni=escl,
    )


async def giorni_di_spesa(
    session: AsyncSession, *, user_id: uuid.UUID
) -> list[tuple[date, Catena]]:
    """(giorno, catena) di ogni scontrino confermato dell'utente (`receipt` nasce solo alla
    conferma della bozza), senza doppioni."""
    righe = await session.execute(
        select(Receipt.data_ora, Receipt.catena).where(Receipt.user_id == user_id).distinct()
    )
    return sorted({(r.data_ora.date(), Catena(r.catena)) for r in righe})


@dataclass(frozen=True, slots=True)
class PrezziPagati:
    """Per gruppo: le osservazioni per il prezzo di riferimento (tutte le catene) e l'ultimo
    prezzo pagato per catena e misura (mediana delle righe del giorno più recente)."""

    riferimenti: dict[uuid.UUID, dict[Misura, Decimal | None]] = field(default_factory=dict)
    ultimi: dict[uuid.UUID, dict[Catena, dict[Misura, Decimal]]] = field(default_factory=dict)


async def prezzi_pagati(
    session: AsyncSession, *, user_id: uuid.UUID, gruppi: Iterable[uuid.UUID]
) -> PrezziPagati:
    gruppi = list(gruppi)
    if not gruppi:
        return PrezziPagati()
    v = PRICE_OBSERVATION.c
    righe = await session.execute(
        select(
            v.group_id,
            v.catena,
            v.data,
            v.prezzo_unitario,
            Product.unita_di_vendita,
            Product.unita_base,
            Product.dimensione_base.is_not(None).label("ha_dimensione"),
        )
        .join(Product, (Product.id == v.product_id) & (Product.user_id == v.user_id))
        .where(
            v.user_id == user_id,
            v.fonte == "scontrino",
            v.promo.is_(False),
            v.group_id.in_(gruppi),
        )
    )
    osservazioni: dict[uuid.UUID, dict[Misura, list[Osservazione]]] = defaultdict(dict)
    per_catena: dict[tuple[uuid.UUID, Catena, Misura], dict[date, list[Decimal]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for r in righe:
        if r.prezzo_unitario is None or r.prezzo_unitario <= 0:
            continue
        misura = misura_pagata(
            UnitaDiVendita(r.unita_di_vendita),
            None if r.unita_base is None else UnitaBase(r.unita_base),
            r.ha_dimensione,
        )
        if misura is None:
            continue
        osservazioni[r.group_id].setdefault(misura, []).append(
            Osservazione(r.data, r.prezzo_unitario)
        )
        per_catena[(r.group_id, Catena(r.catena), misura)][r.data].append(r.prezzo_unitario)
    riferimenti = {
        g: {m: prezzo_di_riferimento(o) for m, o in per_misura.items()}
        for g, per_misura in osservazioni.items()
    }
    ultimi: dict[uuid.UUID, dict[Catena, dict[Misura, Decimal]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for (g, catena, misura), per_giorno in per_catena.items():
        ultimo_giorno = max(per_giorno)
        ultimi[g][catena][misura] = Decimal(median(per_giorno[ultimo_giorno]))
    return PrezziPagati(
        riferimenti=dict(riferimenti),
        ultimi={g: {c: dict(m) for c, m in pc.items()} for g, pc in ultimi.items()},
    )


@dataclass(frozen=True, slots=True)
class Attributi:
    attributi: frozenset[Attributo]
    verificati: bool


async def attributi_dei_prodotti(
    session: AsyncSession, *, user_id: uuid.UUID, gruppi: Iterable[uuid.UUID]
) -> tuple[dict[uuid.UUID, Attributi], dict[uuid.UUID, Attributi]]:
    """Attributi per prodotto e per gruppo (unione dei prodotti; verificati se tutti lo sono)."""
    gruppi = list(gruppi)
    if not gruppi:
        return {}, {}
    righe = await session.execute(
        select(Product.id, Product.group_id, Product.attributi, Product.attributi_verificati).where(
            Product.user_id == user_id, Product.group_id.in_(gruppi)
        )
    )
    per_prodotto: dict[uuid.UUID, Attributi] = {}
    unione: dict[uuid.UUID, set[Attributo]] = defaultdict(set)
    verificati: dict[uuid.UUID, bool] = {}
    for r in righe:
        attr = frozenset(Attributo(a) for a in r.attributi)
        per_prodotto[r.id] = Attributi(attr, r.attributi_verificati)
        unione[r.group_id] |= attr
        verificati[r.group_id] = verificati.get(r.group_id, True) and r.attributi_verificati
    per_gruppo = {g: Attributi(frozenset(a), verificati[g]) for g, a in unione.items()}
    return per_prodotto, per_gruppo


async def prodotti_delle_offerte(
    session: AsyncSession, *, user_id: uuid.UUID, offerte: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """offerta → prodotto, per le offerte abbinate a un prodotto (alias esatto)."""
    offerte = list(offerte)
    if not offerte:
        return {}
    righe = await session.execute(
        select(Offer.id, Offer.product_id).where(
            Offer.user_id == user_id, Offer.id.in_(offerte), Offer.product_id.is_not(None)
        )
    )
    return {r.id: r.product_id for r in righe}


def offerta_per_lista(
    o: OffertaLetta,
    *,
    unita_base_gruppo: UnitaBase,
    attributi: Attributi | None,
) -> OffertaPerLista:
    confezione = (
        o.confezione_quantita
        if o.confezione_quantita is not None and o.confezione_unita == unita_base_gruppo.value
        else None
    )
    return OffertaPerLista(
        chiave=o.id,
        offerta=OffertaDaGiudicare(
            catena=Catena(o.catena),
            prezzo_unitario=o.prezzo_unitario,
            unita=None if o.unita is None else UnitaBase(o.unita),
            prezzo_confezione=o.prezzo_confezione,
            condizione=CondizioneOfferta(o.condizione),
            stato=StatoProvenienza(o.stato),
        ),
        quantita_minima=o.quantita_minima,
        limite_pezzi=o.limite_pezzi,
        confezione_in_unita_base=confezione,
        attributi=frozenset() if attributi is None else attributi.attributi,
        attributi_verificati=False if attributi is None else attributi.verificati,
    )


async def durate_dei_gruppi(
    session: AsyncSession, *, user_id: uuid.UUID, gruppi: Iterable[uuid.UUID]
) -> dict[uuid.UUID, int | None]:
    """La durata tipica di ogni gruppo (quella del livello 0), per la scorta extra."""
    gruppi = list(gruppi)
    if not gruppi:
        return {}
    righe = await session.execute(
        select(
            ProductGroup.id,
            ProductGroup.tipo_durata,
            ProductGroup.durata_tipica_giorni,
            ProductGroup.categoria,
        ).where(ProductGroup.user_id == user_id, ProductGroup.id.in_(gruppi))
    )
    return {
        r.id: durata_livello_0(
            GruppoDaStimare(TipoDurata(r.tipo_durata), r.durata_tipica_giorni, r.categoria)
        )
        for r in righe
    }


def esclusa_dalla_lista(voce: VoceMagazzino, *, oggi: date) -> bool:
    """Vero se la voce oggi resta fuori dalla lista e dalla scorta extra (ADR 0029): «non lo
    compro più» senza acquisti dopo, o in casa per «Ne ho ancora» fino a `in_casa_fino_al`
    escluso."""
    fino_al = voce.stima.in_casa_fino_al
    return voce.non_lo_compri_piu or (fino_al is not None and oggi < fino_al)


def gruppi_per_lista(
    voci: Sequence[VoceMagazzino],
    *,
    oggi: date,
    offerte: Sequence[OffertaLetta],
    prezzi: PrezziPagati,
    attributi_prodotti: dict[uuid.UUID, Attributi],
    attributi_gruppi: dict[uuid.UUID, Attributi],
    prodotto_offerta: dict[uuid.UUID, uuid.UUID],
    durate: dict[uuid.UUID, int | None],
    quantita_cambiate: dict[uuid.UUID, Decimal] | None = None,
    tolti: Iterable[uuid.UUID] = (),
) -> list[GruppoPerLista]:
    """Un `GruppoPerLista` per ogni voce del magazzino: quantità da comprare oggi (0 se non in
    lista), arrotondata, con le modifiche dell'utente: una quantità cambiata sostituisce la
    stima; un gruppo tolto non c'è (né in lista né nella scorta extra), come uno escluso dai
    feedback (`esclusa_dalla_lista`)."""
    cambiate = quantita_cambiate or {}
    tolti = set(tolti)
    per_gruppo: dict[uuid.UUID, dict[Catena, list[OffertaPerLista]]] = defaultdict(
        lambda: defaultdict(list)
    )
    unita_dei_gruppi = {v.group_id: v.unita_base for v in voci}
    for o in offerte:
        if o.group_id is None or o.group_id not in unita_dei_gruppi:
            continue
        pid = prodotto_offerta.get(o.id)
        attr = attributi_prodotti.get(pid) if pid is not None else attributi_gruppi.get(o.group_id)
        per_gruppo[o.group_id][Catena(o.catena)].append(
            offerta_per_lista(o, unita_base_gruppo=unita_dei_gruppi[o.group_id], attributi=attr)
        )
    risultato = []
    for v in voci:
        if v.group_id in tolti or esclusa_dalla_lista(v, oggi=oggi):
            continue  # tolto dall'utente o escluso dai feedback: né in lista né scorta extra
        if v.group_id in cambiate:
            # Arrotondata come la stima: a pezzi un intero (2,5 pezzi → 3), kg e L al decimale.
            cambiata = max(Decimal(0), cambiate[v.group_id])
            quantita = cambiata and arrotonda_quantita(cambiata, v.unita_base)
        else:
            grezza = da_comprare(v.stima, v.tipo_durata, oggi=oggi)
            quantita = Decimal(0) if grezza is None else arrotonda_quantita(grezza, v.unita_base)
        adesso = scorta(v.stima, v.tipo_durata, oggi=oggi)
        risultato.append(
            GruppoPerLista(
                group_id=v.group_id,
                nome=v.nome_gruppo,
                unita_base=v.unita_base,
                quantita=quantita,
                offerte={c: tuple(o) for c, o in per_gruppo.get(v.group_id, {}).items()},
                ultimi_pagati=prezzi.ultimi.get(v.group_id, {}),
                riferimenti=prezzi.riferimenti.get(v.group_id, {}),
                tipo_durata=v.tipo_durata,
                tasso_consumo=v.stima.tasso_consumo,
                livello_confidenza=v.stima.livello_confidenza,
                residuo=adesso.residuo,
                durata_tipica_giorni=durate.get(v.group_id),
                giorni_alla_scadenza=_giorni_alla_scadenza(v, oggi),
            )
        )
    return risultato


def _giorni_alla_scadenza(voce: VoceMagazzino, oggi: date) -> int | None:
    """Giorni da oggi alla scadenza inserita a mano compresa (`scadenza_reale`, ADR 0029); None
    senza scadenza o per gli altri `tipo_durata`."""
    scadenza = voce.stima.scadenza_reale
    if voce.tipo_durata is not TipoDurata.SCADENZA_REALE or scadenza is None:
        return None
    return max(0, (scadenza - oggi).days + 1)


@dataclass(frozen=True, slots=True)
class DatiPerLaLista:
    preferenze: Preferenze
    giorni_di_spesa: list[tuple[date, Catena]]
    gruppi: list[GruppoPerLista]


async def leggi_dati_per_la_lista(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    voci: Sequence[VoceMagazzino],
    oggi: date,
    quantita_cambiate: dict[uuid.UUID, Decimal] | None = None,
    tolti: Iterable[uuid.UUID] = (),
) -> DatiPerLaLista:
    """Tutto quello che serve alla lista ottimizzata, per le voci del magazzino date."""
    offerte = await offerte_valide(session_factory, user_id=user_id, oggi=oggi)
    gruppi = [v.group_id for v in voci]
    async with session_factory() as session:
        preferenze = await leggi_preferenze(session, user_id=user_id)
        giorni = await giorni_di_spesa(session, user_id=user_id)
        prezzi = await prezzi_pagati(session, user_id=user_id, gruppi=gruppi)
        per_prodotto, per_gruppo = await attributi_dei_prodotti(
            session, user_id=user_id, gruppi=gruppi
        )
        prodotto_offerta = await prodotti_delle_offerte(
            session, user_id=user_id, offerte=[o.id for o in offerte]
        )
        durate = await durate_dei_gruppi(session, user_id=user_id, gruppi=gruppi)
    return DatiPerLaLista(
        preferenze=preferenze,
        giorni_di_spesa=giorni,
        gruppi=gruppi_per_lista(
            voci,
            oggi=oggi,
            offerte=offerte,
            prezzi=prezzi,
            attributi_prodotti=per_prodotto,
            attributi_gruppi=per_gruppo,
            prodotto_offerta=prodotto_offerta,
            durate=durate,
            quantita_cambiate=quantita_cambiate,
            tolti=tolti,
        ),
    )


# --- `shopping_list`: proposta aperta, approvazione, scarto -------------------------------


async def nuova_proposta(session_factory: FabbricaSessioni, *, user_id: uuid.UUID) -> uuid.UUID:
    """Una riga `proposta` nuova (il suo id è il `thread_id` del grafo); le proposte aperte
    dell'utente passano a `scartata`."""
    async with session_factory() as session, session.begin():
        await session.execute(
            update(ShoppingList)
            .where(
                ShoppingList.user_id == user_id,
                ShoppingList.stato == StatoListaSpesa.PROPOSTA.value,
            )
            .values(stato=StatoListaSpesa.SCARTATA.value)
        )
        return await session.scalar(
            insert(ShoppingList).values(user_id=user_id).returning(ShoppingList.id)
        )


async def proposta_aperta(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID
) -> uuid.UUID | None:
    async with session_factory() as session:
        return await session.scalar(
            select(ShoppingList.id)
            .where(
                ShoppingList.user_id == user_id,
                ShoppingList.stato == StatoListaSpesa.PROPOSTA.value,
            )
            .order_by(ShoppingList.creata_il.desc())
            .limit(1)
        )


async def chiudi_proposta(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    lista_id: uuid.UUID,
    approvata: bool,
    righe: list[dict[str, object]] | None = None,
    totale: Decimal | None = None,
    risparmio: Decimal | None = None,
    spiegazione: list[str] | None = None,
    testo: str | None = None,
) -> bool:
    """Approva (con righe, totali, spiegazione e testo) o scarta la proposta aperta
    `lista_id` dell'utente. `False` se non è sua o non è più aperta."""
    valori: dict[str, object] = {
        "stato": (StatoListaSpesa.APPROVATA if approvata else StatoListaSpesa.SCARTATA).value
    }
    if approvata:
        valori |= {
            "approvata_il": func.now(),
            "righe": righe,
            "totale": totale,
            "risparmio": risparmio,
            "spiegazione": spiegazione,
            "testo": testo,
        }
    async with session_factory() as session, session.begin():
        riga = await session.execute(
            update(ShoppingList)
            .where(
                ShoppingList.id == lista_id,
                ShoppingList.user_id == user_id,
                ShoppingList.stato == StatoListaSpesa.PROPOSTA.value,
            )
            .values(**valori)
            .returning(ShoppingList.id)
        )
        return riga.scalar_one_or_none() is not None


@dataclass(frozen=True, slots=True)
class ListaApprovata:
    id: uuid.UUID
    approvata_il: datetime
    righe: list[dict[str, object]]
    totale: Decimal | None
    risparmio: Decimal | None
    spiegazione: list[str]
    testo: str


async def ultima_approvata(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID
) -> ListaApprovata | None:
    async with session_factory() as session:
        r = (
            await session.execute(
                select(ShoppingList)
                .where(
                    ShoppingList.user_id == user_id,
                    ShoppingList.stato == StatoListaSpesa.APPROVATA.value,
                )
                .order_by(ShoppingList.approvata_il.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if r is None or r.approvata_il is None:
        return None
    return ListaApprovata(
        id=r.id,
        approvata_il=r.approvata_il,
        righe=list(r.righe or []),
        totale=r.totale,
        risparmio=r.risparmio,
        spiegazione=list(r.spiegazione or []),
        testo=r.testo or "",
    )
