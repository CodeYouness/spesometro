"""Coda di revisione: l'elenco di ciò che il matching ha deciso da solo e le azioni su di esso.

Spec del matching («Coda di revisione», Q12), ADR 0021 e 0014, GLOSSARY («Coda di revisione»).
La coda non è un cancello: i dati `auto` sono già usati; la revisione è lo `stato` della
provenienza, non una riga separata.

**Elemento in revisione** (definizione unica, `_alias_in_revisione` e `_prodotto_in_revisione`):
un `ProductAlias` `auto` (un abbinamento) o un `Product` `auto` (gruppo, formato, attributi).
`conta_elementi_in_revisione` li conta per utente (la home la riusa); `elementi_in_revisione`
li elenca a confidenza crescente. `prodotti_da_verificare` elenca a parte i prodotti già
confermati con gli attributi non verificati: non sono in revisione, ma restano «da verificare».

Le funzioni ricevono la sessione e lavorano dentro la transazione di chi chiama; ogni query e
ogni scrittura filtra per `user_id`. Un'azione su un elemento di un altro utente, o non più
`auto`, non scrive nulla e restituisce `False`. Le azioni dei ticket 14–17 (cambia prodotto,
cambia gruppo, correggi, rifiuta) si aggiungono qui accanto a `conferma_*`.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from spesometro_core import Fonte, StatoProvenienza, TipoDurata, UnitaBase
from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.decisione_matching import gruppo_ammissibile
from spesometro_core.matching_modello import GruppoCandidato, GruppoNuovo
from sqlalchemy import ColumnElement, Float, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.catalogo import crea_gruppo, valori_gruppo
from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine


@dataclass(frozen=True, slots=True)
class AbbinamentoInRevisione:
    """Un alias `auto`: il testo grezzo di una catena abbinato a un prodotto dal matching."""

    id: uuid.UUID
    confidenza: Decimal | None
    testo_grezzo: str
    catena: str
    product_id: uuid.UUID
    nome_prodotto: str


@dataclass(frozen=True, slots=True)
class ProdottoInRevisione:
    """Un `Product` come lo mostra la revisione: nome, marca, gruppo, formato e attributi
    proposti dal modello. In coda è `auto`; tra i «da verificare» è `rivisto`."""

    id: uuid.UUID
    confidenza: Decimal | None
    stato: str
    nome: str
    marca: str | None
    group_id: uuid.UUID | None
    nome_gruppo: str | None
    unita_di_vendita: str
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    dimensione_base: Decimal | None
    unita_base: str | None
    attributi: tuple[str, ...]
    attributi_verificati: bool
    dimensione_stimata: bool


type ElementoInRevisione = AbbinamentoInRevisione | ProdottoInRevisione


def _alias_in_revisione(user_id: uuid.UUID) -> ColumnElement[bool]:
    return (ProductAlias.user_id == user_id) & (ProductAlias.stato == StatoProvenienza.AUTO.value)


def _prodotto_in_revisione(user_id: uuid.UUID) -> ColumnElement[bool]:
    return (Product.user_id == user_id) & (Product.stato == StatoProvenienza.AUTO.value)


def ordina_per_confidenza(elementi: Iterable[ElementoInRevisione]) -> list[ElementoInRevisione]:
    """A confidenza crescente: prima i casi meno sicuri. Senza confidenza vale come la più
    bassa; a pari confidenza prima gli abbinamenti, poi per id (ordine stabile)."""

    def chiave(e: ElementoInRevisione) -> tuple[Decimal, int, str]:
        confidenza = Decimal(-1) if e.confidenza is None else e.confidenza
        return (confidenza, 0 if isinstance(e, AbbinamentoInRevisione) else 1, str(e.id))

    return sorted(elementi, key=chiave)


def _prodotto(riga: Any) -> ProdottoInRevisione:
    p = riga.Product
    return ProdottoInRevisione(
        id=p.id,
        confidenza=p.confidenza,
        stato=p.stato,
        nome=p.nome,
        marca=p.marca,
        group_id=p.group_id,
        nome_gruppo=riga.nome_gruppo,
        unita_di_vendita=p.unita_di_vendita,
        dimensione_originale_quantita=p.dimensione_originale_quantita,
        dimensione_originale_unita=p.dimensione_originale_unita,
        dimensione_base=p.dimensione_base,
        unita_base=p.unita_base,
        attributi=tuple(p.attributi),
        attributi_verificati=p.attributi_verificati,
        dimensione_stimata=p.dimensione_stimata,
    )


async def elementi_in_revisione(
    session: AsyncSession, *, user_id: uuid.UUID
) -> Sequence[ElementoInRevisione]:
    """Gli elementi in revisione dell'utente, a confidenza crescente."""
    alias = (
        await session.execute(
            select(
                ProductAlias.id,
                ProductAlias.confidenza,
                ProductAlias.testo_grezzo,
                ProductAlias.catena,
                ProductAlias.product_id,
                Product.nome,
            )
            .join(
                Product,
                (Product.id == ProductAlias.product_id) & (Product.user_id == user_id),
            )
            .where(_alias_in_revisione(user_id))
        )
    ).all()
    prodotti = await _prodotti(session, user_id=user_id, dove=_prodotto_in_revisione(user_id))
    return ordina_per_confidenza([AbbinamentoInRevisione(*riga) for riga in alias] + prodotti)


async def prodotti_da_verificare(
    session: AsyncSession, *, user_id: uuid.UUID
) -> Sequence[ProdottoInRevisione]:
    """I prodotti `rivisto` dell'utente con gli attributi non ancora verificati, per nome.

    Non sono elementi in revisione (la conferma li ha tolti dalla coda e la home non li conta),
    ma la pagina continua a segnarli «da verificare»: la conferma non vale per gli attributi
    (Q20, ADR 0021 punto 10), che si verificano solo con la spunta della correzione."""
    prodotti = await _prodotti(
        session,
        user_id=user_id,
        dove=(Product.user_id == user_id)
        & (Product.stato == StatoProvenienza.RIVISTO.value)
        & Product.attributi_verificati.is_(False),
    )
    return sorted(prodotti, key=lambda p: (p.nome, str(p.id)))


async def _prodotti(
    session: AsyncSession, *, user_id: uuid.UUID, dove: ColumnElement[bool]
) -> list[ProdottoInRevisione]:
    righe = (
        await session.execute(
            select(Product, ProductGroup.nome.label("nome_gruppo"))
            .outerjoin(
                ProductGroup,
                (ProductGroup.id == Product.group_id) & (ProductGroup.user_id == user_id),
            )
            .where(dove)
        )
    ).all()
    return [_prodotto(riga) for riga in righe]


async def conta_elementi_in_revisione(session: AsyncSession, *, user_id: uuid.UUID) -> int:
    """Quanti elementi in revisione ha l'utente: alias `auto` più prodotti `auto`."""
    alias = await session.scalar(
        select(func.count()).select_from(ProductAlias).where(_alias_in_revisione(user_id))
    )
    prodotti = await session.scalar(
        select(func.count()).select_from(Product).where(_prodotto_in_revisione(user_id))
    )
    return (alias or 0) + (prodotti or 0)


def valori_conferma_abbinamento() -> dict[str, Any]:
    """Cosa scrive la conferma di un abbinamento: l'alias passa a `rivisto` e da lì vale per le
    righe future uguali con confidenza 1 (passo alias). Fonte e confidenza restano quelle del
    matching: la revisione è lo `stato`."""
    return {"stato": StatoProvenienza.RIVISTO.value}


async def conferma_abbinamento(
    session: AsyncSession, *, user_id: uuid.UUID, alias_id: uuid.UUID
) -> bool:
    """Conferma l'alias `auto` dell'utente; `False` (nulla scritto) se non è suo o non è `auto`."""
    confermato = await session.scalar(
        update(ProductAlias)
        .where(ProductAlias.id == alias_id, _alias_in_revisione(user_id))
        .values(**valori_conferma_abbinamento())
        .returning(ProductAlias.id)
    )
    return confermato is not None


def valori_conferma_prodotto() -> dict[str, Any]:
    """Cosa scrive la conferma di un prodotto: `rivisto` (vale per abbinamento, gruppo e formato,
    compresa l'`unita_di_vendita` proposta) e `dimensione_stimata` falsa, così il suo prezzo
    unitario entra in `price_observation`. Mai `attributi_verificati` (Q20, ADR 0021 punto 10):
    diventa vero solo con la spunta esplicita della correzione."""
    return {"stato": StatoProvenienza.RIVISTO.value, "dimensione_stimata": False}


async def conferma_prodotto(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID
) -> bool:
    """Conferma il `Product` `auto` dell'utente; `False` (nulla scritto) se non è suo o non è
    `auto`."""
    confermato = await session.scalar(
        update(Product)
        .where(Product.id == product_id, _prodotto_in_revisione(user_id))
        .values(**valori_conferma_prodotto())
        .returning(Product.id)
    )
    return confermato is not None


async def _prodotto_dell_utente(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID
) -> bool:
    trovato = await session.scalar(
        select(Product.id).where(Product.id == product_id, Product.user_id == user_id)
    )
    return trovato is not None


def _righe_del_testo(user_id: uuid.UUID, *, catena: str, testo_grezzo: str) -> ColumnElement[bool]:
    """Le righe dell'utente con quel testo grezzo negli scontrini di quella catena."""
    scontrini_della_catena = select(Receipt.id).where(
        Receipt.user_id == user_id, Receipt.catena == catena
    )
    return (
        (ReceiptLine.user_id == user_id)
        & (ReceiptLine.testo_grezzo == testo_grezzo)
        & ReceiptLine.receipt_id.in_(scontrini_della_catena)
    )


async def cambia_prodotto(
    session: AsyncSession, *, user_id: uuid.UUID, alias_id: uuid.UUID, product_id: uuid.UUID
) -> bool:
    """Corregge l'abbinamento `alias_id` verso il prodotto `product_id` scelto dall'utente.

    Il vecchio alias diventa `rifiutato`, ne nasce uno `rivisto` (`fonte` `umano`) con la stessa
    catena e lo stesso testo verso il prodotto scelto, e le righe dell'utente con quel testo e
    quella catena passano al prodotto scelto, con la loro provenienza. Prima il rifiuto, poi
    l'alias nuovo: una sola riga non rifiutata per utente, catena e testo (ADR 0014 punto 11).
    Da qui il passo alias abbina le righe future uguali al prodotto scelto con confidenza 1.

    `False` (nulla scritto) se l'alias non è dell'utente o non è più `auto`, se il prodotto
    scelto non è suo, o se è lo stesso dell'abbinamento.
    """
    vecchio = (
        await session.execute(
            select(
                ProductAlias.catena,
                ProductAlias.testo_grezzo,
                ProductAlias.testo_normalizzato,
                ProductAlias.product_id,
            )
            .where(ProductAlias.id == alias_id, _alias_in_revisione(user_id))
            .with_for_update()
        )
    ).one_or_none()
    if vecchio is None or vecchio.product_id == product_id:
        return False
    if not await _prodotto_dell_utente(session, user_id=user_id, product_id=product_id):
        return False
    await session.execute(
        update(ProductAlias)
        .where(ProductAlias.id == alias_id)
        .values(stato=StatoProvenienza.RIFIUTATO.value)
    )
    await session.execute(
        insert(ProductAlias).values(
            user_id=user_id,
            catena=vecchio.catena,
            testo_grezzo=vecchio.testo_grezzo,
            testo_normalizzato=vecchio.testo_normalizzato,
            product_id=product_id,
            fonte=Fonte.UMANO.value,
            stato=StatoProvenienza.RIVISTO.value,
        )
    )
    await session.execute(
        update(ReceiptLine)
        .where(
            _righe_del_testo(user_id, catena=vecchio.catena, testo_grezzo=vecchio.testo_grezzo),
            ReceiptLine.non_prodotto.is_(False),
        )
        .values(product_id=product_id)
    )
    return True


@dataclass(frozen=True, slots=True)
class ProdottoTrovato:
    """Un prodotto del catalogo dell'utente trovato dalla ricerca della revisione."""

    id: uuid.UUID
    nome: str
    marca: str | None
    nome_gruppo: str | None


# Somiglianza minima (`word_similarity` di `pg_trgm`) perché un nome con un errore di battitura
# sia trovato; sotto, solo i nomi che contengono il testo cercato.
SOGLIA_RICERCA = 0.5
LIMITE_RICERCA = 20


async def cerca_prodotti(
    session: AsyncSession, *, user_id: uuid.UUID, testo: str, limite: int = LIMITE_RICERCA
) -> Sequence[ProdottoTrovato]:
    """I prodotti dell'utente il cui nome contiene `testo` o gli somiglia a trigrammi, i più
    simili prima (poi per nome). Testo vuoto (input svuotato, `''`): tutto il catalogo, per nome.
    Mai prodotti di altri utenti."""
    cercato = testo.strip()
    # `pg_trgm` sta nello schema `extensions` (ADR 0014, punto 19).
    somiglianza = func.extensions.word_similarity(cercato, Product.nome, type_=Float)
    query = (
        select(Product.id, Product.nome, Product.marca, ProductGroup.nome.label("nome_gruppo"))
        .outerjoin(
            ProductGroup,
            (ProductGroup.id == Product.group_id) & (ProductGroup.user_id == user_id),
        )
        .where(Product.user_id == user_id)
    )
    if cercato:
        query = query.where(
            Product.nome.icontains(cercato, autoescape=True) | (somiglianza >= SOGLIA_RICERCA)
        ).order_by(somiglianza.desc())
    righe = await session.execute(query.order_by(Product.nome, Product.id).limit(limite))
    return [ProdottoTrovato(r.id, r.nome, r.marca, r.nome_gruppo) for r in righe]


# Cambia gruppo, gruppo nuovo (ticket 15).


@dataclass(frozen=True, slots=True)
class CampoNonValido:
    """Un campo di un'azione della revisione non valido: la pagina mostra `messaggio` e non si
    scrive nulla."""

    messaggio: str


def gruppi_proponibili(
    gruppi: Iterable[GruppoCandidato], prodotto: ProdottoInRevisione
) -> list[GruppoCandidato]:
    """I gruppi verso cui spostare il prodotto: quelli con la sua stessa `unità_base` (ADR 0014
    punto 9), tranne il suo. Senza `unità_base` nessuno."""
    if prodotto.unita_base is None:
        return []
    unita_base = UnitaBase(prodotto.unita_base)
    return [
        g
        for g in gruppi
        if g.id != prodotto.group_id
        and gruppo_ammissibile(unita_base_prodotto=unita_base, unita_base_gruppo=g.unita_base)
    ]


_DURATA_NON_VALIDA = "La durata tipica è un numero intero di giorni maggiore di zero."


def leggi_gruppo_nuovo(
    nome: str, categoria: str, *, tipo_durata: str = "", durata: str = ""
) -> GruppoNuovo | CampoNonValido:
    """Il gruppo nuovo dai campi del dialogo (testi; un campo svuotato è `''`, cioè mancante).

    La categoria viene dalla lista chiusa; `tipo_durata` e durata tipica, se mancanti, sono
    quelli della categoria (spec, «Categorie»), altrimenti quelli scelti dall'utente: il gruppo
    ha durata propria. Solo `durata_stimata` ha una durata; per `scadenza_reale` e
    `non_deperibile` la durata scritta si ignora.
    """
    nome = nome.strip()
    if not nome:
        return CampoNonValido("Il nome del gruppo è obbligatorio.")
    if categoria not in {c.value for c in Categoria}:
        return CampoNonValido("Scegli una categoria dalla lista.")
    di_default = CATEGORIE[Categoria(categoria)]
    if not tipo_durata:
        tipo = di_default.tipo_durata
    elif tipo_durata in {t.value for t in TipoDurata}:
        tipo = TipoDurata(tipo_durata)
    else:
        return CampoNonValido("Scegli il tipo di durata dalla lista.")
    if tipo is not TipoDurata.DURATA_STIMATA:
        return GruppoNuovo(nome, Categoria(categoria), tipo, None)
    durata = durata.strip()
    if not durata:
        if di_default.durata_tipica_giorni is None:
            return CampoNonValido("Indica la durata tipica in giorni.")
        return GruppoNuovo(nome, Categoria(categoria), tipo, di_default.durata_tipica_giorni)
    if not durata.isdecimal() or int(durata) <= 0:
        return CampoNonValido(_DURATA_NON_VALIDA)
    return GruppoNuovo(nome, Categoria(categoria), tipo, int(durata))


def valori_cambio_gruppo(group_id: uuid.UUID) -> dict[str, Any]:
    """Cosa scrive lo spostamento di un prodotto: il gruppo nuovo e, come alla conferma, `rivisto`
    con `dimensione_stimata` falsa (la revisione del prodotto vale per gruppo e formato). Mai
    `attributi_verificati`."""
    return {**valori_conferma_prodotto(), "group_id": group_id}


async def _unita_base_in_revisione(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID
) -> tuple[UnitaBase | None, Decimal | None] | None:
    """`unità_base` e dimensione del prodotto `auto` dell'utente, bloccato fino al commit;
    `None` se non è suo o non è più `auto`."""
    riga = (
        await session.execute(
            select(Product.unita_base, Product.dimensione_base)
            .where(Product.id == product_id, _prodotto_in_revisione(user_id))
            .with_for_update()
        )
    ).one_or_none()
    if riga is None:
        return None
    return (None if riga.unita_base is None else UnitaBase(riga.unita_base)), riga.dimensione_base


async def cambia_gruppo(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID, group_id: uuid.UUID
) -> bool:
    """Sposta il prodotto `auto` dell'utente nel suo gruppo `group_id` e lo porta a `rivisto`.

    `False` (nulla scritto) se il prodotto non è suo o non è più `auto`, se il gruppo non è suo,
    o se ha un'altra `unità_base` (ADR 0014 punto 9)."""
    prodotto = await _unita_base_in_revisione(session, user_id=user_id, product_id=product_id)
    if prodotto is None or prodotto[0] is None:
        return False
    unita_base_gruppo = await session.scalar(
        select(ProductGroup.unita_base).where(
            ProductGroup.id == group_id, ProductGroup.user_id == user_id
        )
    )
    if unita_base_gruppo is None or not gruppo_ammissibile(
        unita_base_prodotto=prodotto[0], unita_base_gruppo=UnitaBase(unita_base_gruppo)
    ):
        return False
    await session.execute(
        update(Product)
        .where(Product.id == product_id, Product.user_id == user_id)
        .values(**valori_cambio_gruppo(group_id))
    )
    return True


async def sposta_in_gruppo_nuovo(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID, gruppo: GruppoNuovo
) -> uuid.UUID | None:
    """Crea il gruppo nuovo (`leggi_gruppo_nuovo`) con `unità_base` e formato di riferimento del
    prodotto, ci sposta il prodotto `auto` dell'utente e lo porta a `rivisto`; restituisce l'id
    del gruppo. `None` (nulla scritto) se il prodotto non è suo, non è più `auto` o non ha
    `unità_base`."""
    prodotto = await _unita_base_in_revisione(session, user_id=user_id, product_id=product_id)
    if prodotto is None or prodotto[0] is None:
        return None
    unita_base, dimensione = prodotto
    group_id = await crea_gruppo(
        session,
        valori_gruppo(
            gruppo, user_id=user_id, unita_base=unita_base, formato_riferimento=dimensione
        ),
    )
    await session.execute(
        update(Product)
        .where(Product.id == product_id, Product.user_id == user_id)
        .values(**valori_cambio_gruppo(group_id))
    )
    return group_id
