"""Catalogo dell'utente per il matching: righe da abbinare e scrittura di prodotti, gruppi e alias.

Spec del matching («Dove sta il codice»), ADR 0014 e 0021. Le funzioni `valori_*` sono pure:
dalla decisione del dominio ai valori delle righe di `Product`, `ProductGroup` e
`ProductAlias`. Le altre leggono o scrivono nella sessione ricevuta, dentro la transazione di chi
chiama; ogni query filtra per `user_id` (il catalogo è per utente, ADR 0014 punto 8).
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from spesometro_core import Catena, Fonte, StatoProvenienza, UnitaBase, UnitaDiVendita
from spesometro_core.categorie import Categoria
from spesometro_core.decisione_matching import Candidato, FormatoProdotto, riduci_candidati
from spesometro_core.matching_modello import (
    CandidatoProdotto,
    DimensioneBase,
    GruppoCandidato,
    GruppoNuovo,
    ProdottoNuovo,
)
from spesometro_core.normalizzazione import Dimensione
from sqlalchemy import ColumnElement, Float, func, insert, select, text, union_all, update
from sqlalchemy.dialects.postgresql import insert as insert_pg
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine

# Precisione della colonna `confidenza` della provenienza (`numeric(4,3)`).
_PRECISIONE_CONFIDENZA = Decimal("0.001")


def _confidenza(valore: Decimal) -> Decimal:
    return valore.quantize(_PRECISIONE_CONFIDENZA)


def valori_prodotto(
    prodotto: ProdottoNuovo,
    *,
    dimensione_letta: Dimensione | None,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
    group_id: uuid.UUID,
) -> dict[str, Any]:
    """I valori del `Product` nuovo proposto dal modello per una riga dello scontrino.

    Provenienza: `scontrino`, id del `Receipt`, `auto`, confidenza del modello. Gli attributi non
    sono mai verificati (story 11: le allergie restano fail-closed). `dimensione_letta` è il
    formato stampato sulla riga, se la regex l'ha letto: la dimensione originale è quella, nella
    sua unità (multipack portato al totale); altrimenti la dimensione, se c'è, l'ha proposta il
    modello in `unita_base` ed è stimata.
    """
    if prodotto.dimensione is None:
        quantita_originale, unita_originale = None, None
    elif dimensione_letta is not None and not prodotto.dimensione_stimata:
        quantita_originale = dimensione_letta.pezzi * dimensione_letta.quantita
        unita_originale = dimensione_letta.unita
    else:
        quantita_originale, unita_originale = prodotto.dimensione, prodotto.unita_base.value
    return {
        "user_id": user_id,
        "nome": prodotto.nome,
        "marca": prodotto.marca,
        "group_id": group_id,
        "unita_di_vendita": prodotto.unita_di_vendita.value,
        "dimensione_originale_quantita": quantita_originale,
        "dimensione_originale_unita": unita_originale,
        "dimensione_base": prodotto.dimensione,
        "unita_base": prodotto.unita_base.value,
        "attributi": sorted(a.value for a in prodotto.attributi),
        "attributi_verificati": False,
        "dimensione_stimata": prodotto.dimensione_stimata,
        "fonte": Fonte.SCONTRINO.value,
        "fonte_id": receipt_id,
        "stato": StatoProvenienza.AUTO.value,
        "confidenza": _confidenza(prodotto.confidenza),
    }


def valori_gruppo(
    gruppo: GruppoNuovo,
    *,
    user_id: uuid.UUID,
    unita_base: UnitaBase,
    formato_riferimento: Decimal | None,
) -> dict[str, Any]:
    """I valori del `ProductGroup` nuovo: nome e `tipo_durata` dal modello, categoria dalla lista
    chiusa con la sua durata tipica, `unita_base` e formato di riferimento dal prodotto che lo
    fa nascere. Nessuna provenienza: `product_group` non ne ha (ADR 0014), la copre quella del
    `Product`."""
    return {
        "user_id": user_id,
        "nome": gruppo.nome,
        "categoria": gruppo.categoria.value,
        "unita_base": unita_base.value,
        "formato_riferimento": formato_riferimento,
        "tipo_durata": gruppo.tipo_durata.value,
        "durata_tipica_giorni": gruppo.durata_tipica_giorni,
    }


def valori_alias(
    *,
    user_id: uuid.UUID,
    catena: Catena,
    testo_grezzo: str,
    testo_normalizzato: str,
    product_id: uuid.UUID,
    receipt_id: uuid.UUID,
    confidenza: Decimal,
) -> dict[str, Any]:
    """I valori del `ProductAlias` `auto` di un abbinamento (spec, passo 5)."""
    return {
        "user_id": user_id,
        "catena": catena.value,
        "testo_grezzo": testo_grezzo,
        "testo_normalizzato": testo_normalizzato,
        "product_id": product_id,
        "fonte": Fonte.SCONTRINO.value,
        "fonte_id": receipt_id,
        "stato": StatoProvenienza.AUTO.value,
        "confidenza": _confidenza(confidenza),
    }


@dataclass(frozen=True, slots=True)
class RigaDaAbbinare:
    """Una `ReceiptLine` da abbinare: `product_id` vuoto e `non_prodotto` falso (GLOSSARY).
    `prodotto_forzato`: l'utente ha detto «è un prodotto», la regola del «non prodotto» non
    vale."""

    id: uuid.UUID
    testo_grezzo: str
    quantita: Decimal
    prodotto_forzato: bool = False


@dataclass(frozen=True, slots=True)
class ScontrinoDaAbbinare:
    receipt_id: uuid.UUID
    catena: Catena
    righe: tuple[RigaDaAbbinare, ...]
    """In ordine di testo grezzo (poi di id): lo stesso scontrino dà sempre lo stesso ordine."""


def _da_abbinare() -> Any:
    return ReceiptLine.product_id.is_(None) & ReceiptLine.non_prodotto.is_(False)


async def scontrino_da_abbinare(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> ScontrinoDaAbbinare | None:
    """Catena e righe ancora da abbinare del `Receipt` dell'utente; `None` se il `Receipt` non è
    suo (o non esiste)."""
    catena = await session.scalar(
        select(Receipt.catena).where(Receipt.id == receipt_id, Receipt.user_id == user_id)
    )
    if catena is None:
        return None
    righe = (
        await session.execute(
            select(
                ReceiptLine.id,
                ReceiptLine.testo_grezzo,
                ReceiptLine.quantita,
                ReceiptLine.prodotto_forzato,
            ).where(
                ReceiptLine.user_id == user_id,
                ReceiptLine.receipt_id == receipt_id,
                _da_abbinare(),
            )
        )
    ).all()
    # Ordinate in Python: l'ordine non dipende dalla collation del database.
    ordinate = sorted(
        (RigaDaAbbinare(r.id, r.testo_grezzo, r.quantita, r.prodotto_forzato) for r in righe),
        key=lambda r: (r.testo_grezzo, str(r.id)),
    )
    return ScontrinoDaAbbinare(receipt_id, Catena(catena), tuple(ordinate))


@dataclass(frozen=True, slots=True)
class AliasEsatto:
    """L'alias non rifiutato di un testo grezzo nella catena, col gruppo del suo prodotto."""

    product_id: uuid.UUID
    group_id: uuid.UUID | None
    stato: StatoProvenienza
    confidenza: Decimal | None


async def alias_esatti(
    session: AsyncSession, *, user_id: uuid.UUID, catena: Catena, testi: Collection[str]
) -> dict[str, AliasEsatto]:
    """Per ogni testo grezzo che ne ha uno, l'alias dell'utente nella catena (spec, passo 2).

    Vale anche un alias `auto` (ADR 0021, punto 4), mai uno `rifiutato`. Al più uno per testo:
    l'indice unico degli alias non rifiutati (ADR 0014, punto 11).
    """
    if not testi:
        return {}
    righe = await session.execute(
        select(
            ProductAlias.testo_grezzo,
            ProductAlias.product_id,
            Product.group_id,
            ProductAlias.stato,
            ProductAlias.confidenza,
        )
        .join(
            Product,
            (Product.user_id == ProductAlias.user_id) & (Product.id == ProductAlias.product_id),
        )
        .where(
            ProductAlias.user_id == user_id,
            ProductAlias.catena == catena.value,
            ProductAlias.testo_grezzo.in_(list(testi)),
            ProductAlias.stato != StatoProvenienza.RIFIUTATO.value,
        )
    )
    return {
        r.testo_grezzo: AliasEsatto(
            r.product_id, r.group_id, StatoProvenienza(r.stato), r.confidenza
        )
        for r in righe
    }


async def prodotti_rifiutati(
    session: AsyncSession, *, user_id: uuid.UUID, catena: Catena, testi: Mapping[str, str]
) -> dict[str, frozenset[uuid.UUID]]:
    """Per ogni testo grezzo di `testi` (grezzo → normalizzato), i prodotti che l'utente ha
    rifiutato per quel testo nella catena: alias `rifiutato` con lo stesso testo grezzo o con lo
    stesso testo normalizzato (ticket 17). Un testo senza rifiuti ha l'insieme vuoto."""
    if not testi:
        return {}
    righe = (
        await session.execute(
            select(
                ProductAlias.testo_grezzo, ProductAlias.testo_normalizzato, ProductAlias.product_id
            ).where(
                ProductAlias.user_id == user_id,
                ProductAlias.catena == catena.value,
                ProductAlias.stato == StatoProvenienza.RIFIUTATO.value,
                ProductAlias.testo_grezzo.in_(list(testi))
                | ProductAlias.testo_normalizzato.in_(list(set(testi.values()))),
            )
        )
    ).all()
    return {
        grezzo: frozenset(
            r.product_id
            for r in righe
            if r.testo_grezzo == grezzo or r.testo_normalizzato == normalizzato
        )
        for grezzo, normalizzato in testi.items()
    }


def candidati_da_trigrammi(trovati: Iterable[tuple[uuid.UUID, float]]) -> tuple[Candidato, ...]:
    """Dai risultati della query a trigrammi (prodotto, somiglianza `real` di `pg_trgm`) ai
    candidati: uno per prodotto con la somiglianza più alta tra le sue fonti, i primi 10, in
    ordine di somiglianza (spec, passo 3)."""
    return tuple(riduci_candidati(Candidato.da_trigrammi(p, s) for p, s in trovati))


def prodotto_in_uso(user_id: uuid.UUID) -> ColumnElement[bool]:
    """Il `Product` (della query che la usa) ha almeno una `ReceiptLine` o un alias non
    rifiutato dell'utente.

    Un prodotto `auto` che non è in uso (il matching l'ha creato, poi la revisione ne ha
    rifiutato o cambiato l'unico testo) non è un elemento in revisione e non è candidato per
    nome: resta nel catalogo, ma nessuno lo vede né lo ripropone finché non torna in uso."""
    righe = select(ReceiptLine.id).where(
        ReceiptLine.user_id == user_id, ReceiptLine.product_id == Product.id
    )
    alias = select(ProductAlias.id).where(
        ProductAlias.user_id == user_id,
        ProductAlias.product_id == Product.id,
        ProductAlias.stato != StatoProvenienza.RIFIUTATO.value,
    )
    return righe.exists() | alias.exists()


def _somiglianza(colonna: Any, testo: str) -> Any:
    # `pg_trgm` sta nello schema `extensions` (ADR 0014, punto 19): nel Postgres dei test non è
    # nel `search_path`, su Supabase sì; il nome qualificato vale in entrambi.
    return func.extensions.similarity(colonna, testo, type_=Float)


async def candidati_simili(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    catena: Catena,
    testo_grezzo: str,
    testo_normalizzato: str,
) -> tuple[Candidato, ...]:
    """I primi 10 prodotti dell'utente simili al testo normalizzato di una riga (spec, passo 3).

    Fonti: (a) il `testo_normalizzato` degli alias non rifiutati della stessa catena (ADR 0021,
    punto 8), (b) il nome di ogni `Product` dell'utente, a prescindere dalla catena, tranne i
    prodotti `auto` non più in uso (`prodotto_in_uso`). Scansione
    esatta, senza indice (ADR 0010: con qualche centinaio di prodotti non serve).

    Un prodotto rifiutato dall'utente per questo testo in questa catena (alias `rifiutato`,
    ticket 17) non è mai candidato: così non torna né per somiglianza né come scelta del
    modello, che sceglie solo tra i candidati. Il testo si riconosce dal testo grezzo dell'alias
    rifiutato (vale anche se nel frattempo la normalizzazione è cambiata) o dal suo
    `testo_normalizzato` (vale per i testi grezzi che si normalizzano nello stesso modo).
    """
    da_alias = _somiglianza(ProductAlias.testo_normalizzato, testo_normalizzato)
    da_nome = _somiglianza(Product.nome, testo_normalizzato)
    trovati = union_all(
        select(ProductAlias.product_id.label("product_id"), da_alias.label("somiglianza")).where(
            ProductAlias.user_id == user_id,
            ProductAlias.catena == catena.value,
            ProductAlias.stato != StatoProvenienza.RIFIUTATO.value,
            da_alias > 0,
        ),
        select(Product.id.label("product_id"), da_nome.label("somiglianza")).where(
            Product.user_id == user_id,
            da_nome > 0,
            (Product.stato != StatoProvenienza.AUTO.value) | prodotto_in_uso(user_id),
        ),
    ).subquery()
    rifiutati = select(ProductAlias.product_id).where(
        ProductAlias.user_id == user_id,
        ProductAlias.catena == catena.value,
        (ProductAlias.testo_grezzo == testo_grezzo)
        | (ProductAlias.testo_normalizzato == testo_normalizzato),
        ProductAlias.stato == StatoProvenienza.RIFIUTATO.value,
    )
    righe = await session.execute(
        select(trovati.c.product_id, trovati.c.somiglianza)
        .where(trovati.c.product_id.not_in(rifiutati))
        .order_by(trovati.c.somiglianza.desc(), trovati.c.product_id)
    )
    return candidati_da_trigrammi((r.product_id, r.somiglianza) for r in righe)


async def prodotti_candidati(
    session: AsyncSession, *, user_id: uuid.UUID, prodotti: Collection[uuid.UUID]
) -> dict[uuid.UUID, CandidatoProdotto]:
    """Nome, marca, formato e gruppo di ognuno dei `prodotti` dell'utente, come li riceve il
    modello (spec, «Chiamata al modello»); quelli di altri utenti non ci sono."""
    if not prodotti:
        return {}
    righe = await session.execute(
        select(
            Product.id,
            Product.nome,
            Product.marca,
            Product.dimensione_base,
            Product.unita_base,
            Product.group_id,
        ).where(Product.user_id == user_id, Product.id.in_(list(prodotti)))
    )
    return {
        r.id: CandidatoProdotto(
            id=r.id,
            nome=r.nome,
            marca=r.marca,
            dimensione=(
                DimensioneBase(r.dimensione_base, UnitaBase(r.unita_base))
                if r.dimensione_base is not None and r.unita_base is not None
                else None
            ),
            gruppo_id=r.group_id,
        )
        for r in righe
    }


async def formati_dei_prodotti(
    session: AsyncSession, *, user_id: uuid.UUID, prodotti: Collection[uuid.UUID]
) -> dict[uuid.UUID, FormatoProdotto]:
    """Natura (a peso variabile o no), `unità_base` e `dimensione_base` di ognuno dei `prodotti`
    dell'utente, per la compatibilità con le righe; quelli di altri utenti non ci sono."""
    if not prodotti:
        return {}
    righe = await session.execute(
        select(
            Product.id, Product.unita_di_vendita, Product.unita_base, Product.dimensione_base
        ).where(Product.user_id == user_id, Product.id.in_(list(prodotti)))
    )
    return {
        r.id: FormatoProdotto(
            peso_variabile=r.unita_di_vendita == UnitaDiVendita.PESO_VARIABILE.value,
            unita_base=None if r.unita_base is None else UnitaBase(r.unita_base),
            dimensione_base=r.dimensione_base,
        )
        for r in righe
    }


def categoria_del_gruppo(valore: str | None) -> Categoria | None:
    """La categoria di un gruppo dalla lista chiusa; `None` se manca o è fuori lista (la colonna
    non ha CHECK): il gruppo resta candidato, senza categoria."""
    return Categoria(valore) if valore in {c.value for c in Categoria} else None


async def gruppi_dell_utente(
    session: AsyncSession, *, user_id: uuid.UUID
) -> tuple[GruppoCandidato, ...]:
    """Tutti i gruppi dell'utente, candidati per ogni prodotto nuovo (spec, «Chiamata al
    modello»: Q18), in ordine di nome. Nessun gruppo di altri utenti."""
    righe = await session.execute(
        select(
            ProductGroup.id, ProductGroup.nome, ProductGroup.categoria, ProductGroup.unita_base
        ).where(ProductGroup.user_id == user_id)
    )
    gruppi = (
        GruppoCandidato(r.id, r.nome, categoria_del_gruppo(r.categoria), UnitaBase(r.unita_base))
        for r in righe
    )
    # Ordinati in Python: l'ordine non dipende dalla collation del database.
    return tuple(sorted(gruppi, key=lambda g: (g.nome, str(g.id))))


async def blocca_righe_da_abbinare(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> set[uuid.UUID]:
    """Blocca il `Receipt` dell'utente (`FOR UPDATE`) fino al commit e restituisce le righe
    ancora da abbinare. Due esecuzioni dello stesso matching scrivono una dopo l'altra: la
    seconda trova le righe già abbinate e non le tocca. Nessuna riga se il `Receipt` non è
    dell'utente."""
    bloccato = await session.scalar(
        select(Receipt.id)
        .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
        .with_for_update()
    )
    if bloccato is None:
        return set()
    righe = await session.scalars(
        select(ReceiptLine.id).where(
            ReceiptLine.user_id == user_id, ReceiptLine.receipt_id == receipt_id, _da_abbinare()
        )
    )
    return set(righe)


async def segna_non_prodotto(
    session: AsyncSession, *, user_id: uuid.UUID, righe: Collection[uuid.UUID]
) -> None:
    """`non_prodotto` vero sulle righe, se sono ancora da abbinare."""
    if not righe:
        return
    await session.execute(
        update(ReceiptLine)
        .where(ReceiptLine.user_id == user_id, ReceiptLine.id.in_(list(righe)), _da_abbinare())
        .values(non_prodotto=True)
    )


async def crea_gruppo(session: AsyncSession, valori: dict[str, Any]) -> uuid.UUID:
    """Un `ProductGroup` nuovo dai valori di `valori_gruppo`; restituisce il suo id."""
    return await session.scalar(insert(ProductGroup).values(**valori).returning(ProductGroup.id))


async def crea_prodotto(session: AsyncSession, valori: dict[str, Any]) -> uuid.UUID:
    """Un `Product` nuovo dai valori di `valori_prodotto`; restituisce il suo id."""
    return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def crea_alias(session: AsyncSession, valori: dict[str, Any]) -> None:
    """Il `ProductAlias` dai valori di `valori_alias`.

    Se l'utente ha già un alias non rifiutato per la stessa catena e lo stesso testo grezzo
    (indice unico, ADR 0014 punto 11) non scrive nulla: quell'alias resta com'è.
    """
    await session.execute(
        insert_pg(ProductAlias)
        .values(**valori)
        .on_conflict_do_nothing(
            index_elements=[ProductAlias.user_id, ProductAlias.catena, ProductAlias.testo_grezzo],
            index_where=text(f"stato <> '{StatoProvenienza.RIFIUTATO.value}'"),
        )
    )


async def abbina_righe(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    righe: Collection[uuid.UUID],
    product_id: uuid.UUID,
) -> None:
    """`product_id` sulle righe ancora da abbinare; la loro provenienza non cambia."""
    await session.execute(
        update(ReceiptLine)
        .where(ReceiptLine.user_id == user_id, ReceiptLine.id.in_(list(righe)), _da_abbinare())
        .values(product_id=product_id)
    )
