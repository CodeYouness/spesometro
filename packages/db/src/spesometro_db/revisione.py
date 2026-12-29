"""Coda di revisione: l'elenco di ciò che il matching ha deciso da solo e le azioni su di esso.

Spec del matching («Coda di revisione», Q12), ADR 0021 e 0014, GLOSSARY («Coda di revisione»).
La coda non è un cancello: i dati `auto` sono già usati; la revisione è lo `stato` della
provenienza, non una riga separata.

**Elemento in revisione** (definizione unica, `_alias_in_revisione` e `_prodotto_in_revisione`):
un `ProductAlias` `auto` (un abbinamento) o un `Product` `auto` (gruppo, formato, attributi)
ancora in uso, cioè con righe o con un alias non rifiutato (`catalogo.prodotto_in_uso`): un
prodotto il cui unico testo è stato rifiutato o cambiato non è più in revisione.
`conta_elementi_in_revisione` li conta per utente (la home la riusa); `elementi_in_revisione`
li elenca a confidenza crescente. `prodotti_da_completare` elenca a parte i prodotti già
`rivisto` con gli attributi non verificati o il formato ancora stimato (lo spostamento in un
altro gruppo non mostra il formato): non sono in revisione, ma restano «da completare», con la
correzione e, per il formato, `conferma_formato`.

`formati_da_confermare` elenca i formati stimati dei prodotti comprati, qualunque sia lo `stato`:
sono le domande della scheda in home (S6-2), che risponde con `conferma_formato` («Sì») o
`correggi_formato` («No»). Il «Sì» conferma il formato e basta: un prodotto `auto` resta in coda.

Le funzioni ricevono la sessione e lavorano dentro la transazione di chi chiama; ogni query e
ogni scrittura filtra per `user_id`. Un'azione su un elemento di un altro utente, o non più
`auto` (salvo il formato), non scrive nulla e restituisce `False`.

Azioni: `conferma_*` (ticket 13; `conferma_formato` per il solo formato, di ogni prodotto);
`cambia_prodotto` con la ricerca `cerca_prodotti` (14); `cambia_gruppo` e
`sposta_in_gruppo_nuovo`, con `gruppi_proponibili` e `leggi_gruppo_nuovo` (15), che portano
con sé le offerte del prodotto (`_offerte_seguono_il_prodotto`, ADR 0029 punto 7);
`correggi_prodotto`, con `leggi_correzione` e `valori_correzione` (16), che vale anche per i
prodotti `rivisto` da completare; `rifiuta_abbinamento` (17). Fuori dalla coda,
`righe_messe_da_parte` elenca le righe che la regola ha messo da parte come «non prodotto» e
`segna_come_prodotto` («È un prodotto») le rimette tra quelle da abbinare. Le funzioni
`leggi_*`, `valori_*` e `gruppi_proponibili` sono pure: un campo non valido è un
`CampoNonValido` con il messaggio per la pagina.
"""

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from spesometro_core import (
    Attributo,
    Catena,
    Fonte,
    StatoProvenienza,
    TipoDurata,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.decisione_matching import (
    compatibile_per_peso,
    formato_della_riga,
    gruppo_ammissibile,
)
from spesometro_core.matching_modello import GruppoCandidato, GruppoNuovo
from spesometro_core.normalizzazione import normalizza_riga
from sqlalchemy import (
    ColumnElement,
    Date,
    Float,
    cast,
    exists,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.catalogo import (
    crea_gruppo,
    formati_dei_prodotti,
    prodotto_in_uso,
    valori_gruppo,
)
from spesometro_db.guardrail import ControlloSpesa
from spesometro_db.models import (
    Offer,
    Product,
    ProductAlias,
    ProductGroup,
    Receipt,
    ReceiptLine,
)
from spesometro_db.volantini import accoda_riprova_offerte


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
    """Un `Product` `auto` ancora in uso: con righe o con un alias non rifiutato."""
    return (
        (Product.user_id == user_id)
        & (Product.stato == StatoProvenienza.AUTO.value)
        & prodotto_in_uso(user_id)
    )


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


async def prodotti_da_completare(
    session: AsyncSession, *, user_id: uuid.UUID
) -> Sequence[ProdottoInRevisione]:
    """I prodotti `rivisto` dell'utente con gli attributi non ancora verificati o il formato
    ancora stimato, per nome.

    Non sono elementi in revisione (la conferma o lo spostamento li ha tolti dalla coda e la
    home non li conta), ma la pagina continua a segnarli: la conferma non vale per gli attributi
    (Q20, ADR 0021 punto 10), che si verificano solo con la spunta della correzione; lo
    spostamento in un altro gruppo non vale per il formato, che si conferma (`conferma_formato`)
    o si corregge."""
    prodotti = await _prodotti(
        session,
        user_id=user_id,
        dove=(Product.user_id == user_id)
        & (Product.stato == StatoProvenienza.RIVISTO.value)
        & (Product.attributi_verificati.is_(False) | Product.dimensione_stimata.is_(True)),
    )
    return sorted(prodotti, key=lambda p: (p.nome, str(p.id)))


async def conferma_formato(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID
) -> bool:
    """Conferma il formato stimato di un prodotto dell'utente: `dimensione_stimata` falsa, e il
    suo prezzo unitario entra in `price_observation`. Lo `stato` non cambia: un prodotto `auto`
    resta in coda per abbinamento e gruppo (ADR 0021, punto 2). `False` (nulla scritto) se il
    prodotto non è suo, è rifiutato o il formato non è stimato."""
    confermato = await session.scalar(
        update(Product)
        .where(
            Product.id == product_id,
            Product.user_id == user_id,
            Product.stato != StatoProvenienza.RIFIUTATO.value,
            Product.dimensione_stimata.is_(True),
        )
        .values(dimensione_stimata=False)
        .returning(Product.id)
    )
    return confermato is not None


@dataclass(frozen=True, slots=True)
class FormatoDaConfermare:
    """Il formato stimato di un prodotto comprato, da chiedere all'utente."""

    product_id: uuid.UUID
    nome: str
    marca: str | None
    a_peso: bool
    # Come stampati; `None` per il peso variabile.
    quantita: Decimal | None
    unita: str | None
    giorni_di_acquisto: int
    # Il suo gruppo ha un'offerta valida oggi: la risposta sblocca un verdetto adesso.
    ha_offerta: bool


async def formati_da_confermare(
    session: AsyncSession, *, user_id: uuid.UUID, oggi: date, limite: int = 9
) -> Sequence[FormatoDaConfermare]:
    """I formati stimati dei prodotti che l'utente ha comprato: prima quelli con un'offerta valida
    `oggi`, poi i comprati in più giorni, poi per nome."""
    giorni = (
        select(func.count(func.distinct(cast(Receipt.data_ora, Date))))
        .select_from(ReceiptLine)
        .join(Receipt, (Receipt.id == ReceiptLine.receipt_id) & (Receipt.user_id == user_id))
        .where(
            ReceiptLine.user_id == user_id,
            ReceiptLine.product_id == Product.id,
            ReceiptLine.stato != StatoProvenienza.RIFIUTATO.value,
        )
        .correlate(Product)
        .scalar_subquery()
    )
    ha_offerta = (
        exists()
        .where(
            Offer.user_id == user_id,
            Offer.group_id == Product.group_id,
            Offer.stato != StatoProvenienza.RIFIUTATO.value,
            Offer.validita_da <= oggi,
            Offer.validita_a >= oggi,
        )
        .correlate(Product)
    )
    a_peso = Product.unita_di_vendita == UnitaDiVendita.PESO_VARIABILE.value
    righe = await session.execute(
        select(
            Product.id,
            Product.nome,
            Product.marca,
            a_peso,
            Product.dimensione_originale_quantita,
            Product.dimensione_originale_unita,
            giorni,
            ha_offerta,
        )
        .where(
            Product.user_id == user_id,
            Product.dimensione_stimata.is_(True),
            Product.stato != StatoProvenienza.RIFIUTATO.value,
            Product.group_id.is_not(None),
            giorni > 0,
            # Senza quantità non c'è una domanda da fare.
            a_peso
            | (
                Product.dimensione_originale_quantita.is_not(None)
                & Product.dimensione_originale_unita.is_not(None)
            ),
        )
        .order_by(ha_offerta.desc(), giorni.desc(), Product.nome, Product.id)
        .limit(limite)
    )
    return [FormatoDaConfermare(*riga) for riga in righe]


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


@dataclass(frozen=True, slots=True)
class CampoNonValido:
    """Un campo di un'azione della revisione non valido: la pagina mostra `messaggio` e non si
    scrive nulla."""

    messaggio: str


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
) -> bool | CampoNonValido:
    """Corregge l'abbinamento `alias_id` verso il prodotto `product_id` scelto dall'utente.

    Il vecchio alias diventa `rifiutato`, ne nasce uno `rivisto` (`fonte` `umano`) con la stessa
    catena e lo stesso testo verso il prodotto scelto, e le righe dell'utente con quel testo e
    quella catena passano al prodotto scelto, con la loro provenienza. Prima il rifiuto, poi
    l'alias nuovo: una sola riga non rifiutata per utente, catena e testo (ADR 0014 punto 11).
    Da qui il passo alias abbina le righe future uguali al prodotto scelto con confidenza 1.

    `False` (nulla scritto) se l'alias non è dell'utente o non è più `auto`, se il prodotto
    scelto non è suo, o se è lo stesso dell'abbinamento. `CampoNonValido` (nulla scritto, la
    pagina mostra il messaggio) se una delle righe da spostare non è compatibile per peso col
    prodotto scelto (`compatibile_per_peso`): una riga a peso va solo a un prodotto a peso
    variabile, una riga con un formato stampato mai.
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
    formato = (await formati_dei_prodotti(session, user_id=user_id, prodotti=[product_id])).get(
        product_id
    )
    if formato is None:
        return False
    righe = await session.execute(
        select(ReceiptLine.quantita).where(
            _righe_del_testo(user_id, catena=vecchio.catena, testo_grezzo=vecchio.testo_grezzo),
            ReceiptLine.non_prodotto.is_(False),
        )
    )
    catena = Catena(vecchio.catena)
    if any(
        not compatibile_per_peso(
            formato_della_riga(normalizza_riga(vecchio.testo_grezzo, catena, quantita)), formato
        )
        for quantita in righe.scalars()
    ):
        return CampoNonValido(
            "Il prodotto scelto non è compatibile con le righe: una riga a peso va a un "
            "prodotto a peso variabile, una riga con il formato stampato a una confezione."
        )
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
    """Cosa scrive lo spostamento di un prodotto: il gruppo nuovo e `rivisto`. Il formato non si
    tocca: lo spostamento non lo mostra, quindi uno stimato resta stimato (fuori da
    `price_observation`) e il prodotto resta «da completare» (`prodotti_da_completare`). Mai
    `attributi_verificati`."""
    return {"stato": StatoProvenienza.RIVISTO.value, "group_id": group_id}


async def _offerte_seguono_il_prodotto(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID, group_id: uuid.UUID
) -> None:
    """Le offerte dell'utente abbinate al prodotto (`product_id`, cioè per alias esatto) passano
    al suo gruppo nuovo `group_id`, nella transazione di chi lo sposta (ADR 0029 punto 7). Tutte,
    anche scadute, così lo storico di `price_observation` resta coerente. Nessun modello.

    Quelle che il gruppo nuovo l'hanno rifiutato («non è questo», `gruppo_rifiutato_id`)
    restano senza gruppo, e senza confidenza come ogni offerta non mappata: la riprova delle
    offerte le rivaluta verso gli altri gruppi. Il `product_id` resta (l'alias esatto vale
    ancora: se il prodotto cambia di nuovo gruppo, l'offerta lo segue); `stato` e `confidenza`
    delle offerte spostate restano quelli del matching: l'abbinamento al prodotto non cambia,
    cambia solo il gruppo che ne deriva."""
    dell_utente = (Offer.user_id == user_id) & (Offer.product_id == product_id)
    await session.execute(
        update(Offer)
        .where(dell_utente, Offer.gruppo_rifiutato_id.is_distinct_from(group_id))
        .values(group_id=group_id)
    )
    await session.execute(
        update(Offer)
        .where(dell_utente, Offer.gruppo_rifiutato_id == group_id)
        .values(group_id=None, confidenza=None)
    )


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
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    group_id: uuid.UUID,
    controllo: ControlloSpesa,
) -> bool:
    """Sposta il prodotto `auto` dell'utente nel suo gruppo `group_id` e lo porta a `rivisto`.

    `controllo`: i tetti di spesa della riprova delle offerte che ne nasce, mai della correzione.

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
    await _offerte_seguono_il_prodotto(
        session, user_id=user_id, product_id=product_id, group_id=group_id
    )
    await accoda_riprova_offerte(session, user_id=user_id, controllo=controllo)
    return True


async def sposta_in_gruppo_nuovo(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    gruppo: GruppoNuovo,
    controllo: ControlloSpesa,
) -> uuid.UUID | None:
    """Crea il gruppo nuovo (`leggi_gruppo_nuovo`) con `unità_base` e formato di riferimento del
    prodotto, ci sposta il prodotto `auto` dell'utente e lo porta a `rivisto`; restituisce l'id
    del gruppo. `None` (nulla scritto) se il prodotto non è suo, non è più `auto` o non ha
    `unità_base`. `controllo` come in `cambia_gruppo`."""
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
    await _offerte_seguono_il_prodotto(
        session, user_id=user_id, product_id=product_id, group_id=group_id
    )
    await accoda_riprova_offerte(session, user_id=user_id, controllo=controllo)
    return group_id


# Correggi nome, marca, formato e attributi (ticket 16).

# Unità del formato come stampate: quelle della normalizzazione, più i pezzi (`unità_base`
# `pezzo`, senza conversione).
UNITA_FORMATO = ("g", "kg", "ml", "cl", "l", "pezzo")
_PEZZO = "pezzo"
# Come la quantità che la normalizzazione legge sulla riga: cifre, al più una virgola o un punto.
_QUANTITA = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass(frozen=True, slots=True)
class CampiCorrezione:
    """I campi del dialogo «Correggi», come li dà la pagina: un testo svuotato è `''`."""

    nome: str
    marca: str
    unita_di_vendita: str
    pezzi: str
    quantita: str
    unita: str
    attributi: Sequence[str]
    attributi_verificati: bool


@dataclass(frozen=True, slots=True)
class Correzione:
    """La correzione letta e valida. `unita_base` `None`: nessun formato, vale quella del gruppo
    (o quella che il prodotto ha già)."""

    nome: str
    marca: str | None
    unita_di_vendita: UnitaDiVendita
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    dimensione_base: Decimal | None
    unita_base: UnitaBase | None
    attributi: tuple[Attributo, ...]
    attributi_verificati: bool


_QUANTITA_NON_VALIDA = "La quantità del formato è un numero maggiore di zero."
_PEZZI_NON_VALIDI = "I pezzi sono un numero intero maggiore di zero."


def _formato(
    pezzi_scritti: str, quantita_scritta: str, unita: str
) -> tuple[Decimal, str, Decimal, UnitaBase] | CampoNonValido:
    """Quantità e unità come stampate (multipack portato al totale) e la stessa in `unità_base`,
    con la conversione della normalizzazione (ticket 04)."""
    if unita not in UNITA_FORMATO:
        return CampoNonValido("Scegli l'unità del formato.")
    if not _QUANTITA.fullmatch(quantita_scritta):
        return CampoNonValido(_QUANTITA_NON_VALIDA)
    quantita = Decimal(quantita_scritta.replace(",", "."))
    if quantita <= 0:
        return CampoNonValido(_QUANTITA_NON_VALIDA)
    if not pezzi_scritti:
        pezzi = 1
    elif pezzi_scritti.isdecimal() and int(pezzi_scritti) > 0:
        pezzi = int(pezzi_scritti)
    else:
        return CampoNonValido(_PEZZI_NON_VALIDI)
    if unita == _PEZZO:
        return pezzi * quantita, unita, pezzi * quantita, UnitaBase.PEZZO
    # La stessa funzione che legge il formato sulla riga: «2x125g» → 0,25 kg.
    scritto = format(quantita.normalize(), "f").replace(".", ",")
    letta = normalizza_riga(f"{pezzi}x{scritto}{unita}", Catena.ALTRA, Decimal(1)).dimensione
    if letta is None:  # pragma: no cover - ogni unità di `UNITA_FORMATO` tranne i pezzi si legge
        return CampoNonValido("Scegli l'unità del formato.")
    return pezzi * quantita, letta.unita, letta.quantita_base, letta.unita_base


def leggi_correzione(campi: CampiCorrezione) -> Correzione | CampoNonValido:
    """La correzione dai campi del dialogo, o il primo campo non valido.

    Un campo vuoto è mancante: senza marca, senza formato. Un prodotto a peso variabile è al kg
    e non ha formato (quello scritto si ignora). Gli attributi solo dall'insieme chiuso.
    """
    nome = campi.nome.strip()
    if not nome:
        return CampoNonValido("Il nome è obbligatorio.")
    if campi.unita_di_vendita not in {u.value for u in UnitaDiVendita}:
        return CampoNonValido("Scegli pezzo o peso variabile.")
    fuori = [a for a in campi.attributi if a not in {v.value for v in Attributo}]
    if fuori:
        return CampoNonValido(f"Attributo fuori dall'insieme: {', '.join(fuori)}.")
    vendita = UnitaDiVendita(campi.unita_di_vendita)
    quantita, unita = campi.quantita.strip(), campi.unita.strip()
    if vendita is UnitaDiVendita.PESO_VARIABILE:
        formato: tuple[Decimal | None, str | None, Decimal | None, UnitaBase | None] = (
            None,
            None,
            None,
            UnitaBase.KG,
        )
    elif not quantita and not unita:
        formato = (None, None, None, None)
    elif not quantita:
        return CampoNonValido("Indica la quantità del formato.")
    else:
        letto = _formato(campi.pezzi.strip(), quantita, unita)
        if isinstance(letto, CampoNonValido):
            return letto
        formato = letto
    return Correzione(
        nome=nome,
        marca=campi.marca.strip() or None,
        unita_di_vendita=vendita,
        dimensione_originale_quantita=formato[0],
        dimensione_originale_unita=formato[1],
        dimensione_base=formato[2],
        unita_base=formato[3],
        attributi=tuple(sorted({Attributo(a) for a in campi.attributi})),
        attributi_verificati=campi.attributi_verificati,
    )


def valori_correzione(
    correzione: Correzione, *, unita_base_gruppo: UnitaBase | None, unita_base_attuale: str | None
) -> dict[str, Any] | CampoNonValido:
    """Cosa scrive la correzione: i campi corretti, `rivisto` e `dimensione_stimata` falsa (il
    formato ora è affidabile ed entra in `price_observation`). `attributi_verificati` diventa
    vero solo con la spunta (Q20, ADR 0021 punto 10); senza, resta com'era e non si scrive.

    La `unità_base` del prodotto è quella del formato (kg per il peso variabile); senza formato
    quella del gruppo, o quella che il prodotto ha già. Se non coincide con quella del gruppo la
    correzione non si salva (ADR 0014 punto 9) e il messaggio dice perché.
    """
    unita_base = correzione.unita_base or unita_base_gruppo
    if unita_base is not None and unita_base_gruppo is not None and unita_base != unita_base_gruppo:
        if correzione.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
            return CampoNonValido(
                "Un prodotto a peso variabile è al kg, "
                f"ma il gruppo è in {unita_base_gruppo.value}: cambia gruppo."
            )
        return CampoNonValido(
            f"Il formato è in {unita_base.value}, ma il gruppo è in {unita_base_gruppo.value}: "
            f"scegli un formato in {unita_base_gruppo.value} o cambia gruppo."
        )
    valori: dict[str, Any] = {
        "nome": correzione.nome,
        "marca": correzione.marca,
        "unita_di_vendita": correzione.unita_di_vendita.value,
        "dimensione_originale_quantita": correzione.dimensione_originale_quantita,
        "dimensione_originale_unita": correzione.dimensione_originale_unita,
        "dimensione_base": correzione.dimensione_base,
        "unita_base": unita_base_attuale if unita_base is None else unita_base.value,
        "attributi": [a.value for a in correzione.attributi],
        **valori_conferma_prodotto(),
    }
    if correzione.attributi_verificati:
        valori["attributi_verificati"] = True
    return valori


async def correggi_prodotto(
    session: AsyncSession, *, user_id: uuid.UUID, product_id: uuid.UUID, correzione: Correzione
) -> bool | CampoNonValido:
    """Scrive la correzione (`leggi_correzione`) sul prodotto dell'utente, `auto` (in coda) o già
    `rivisto` (attributi da verificare). È l'unico punto dell'app che rende veri gli attributi.

    `False` (nulla scritto) se il prodotto non è suo (o è rifiutato); `CampoNonValido` (nulla
    scritto) se il formato non è compatibile con l'`unità_base` del gruppo."""
    prodotto = (
        await session.execute(
            select(Product.unita_base, ProductGroup.unita_base.label("unita_base_gruppo"))
            .outerjoin(
                ProductGroup,
                (ProductGroup.id == Product.group_id) & (ProductGroup.user_id == user_id),
            )
            .where(
                Product.id == product_id,
                Product.user_id == user_id,
                Product.stato != StatoProvenienza.RIFIUTATO.value,
            )
            .with_for_update(of=Product)
        )
    ).one_or_none()
    if prodotto is None:
        return False
    valori = valori_correzione(
        correzione,
        unita_base_gruppo=(
            None if prodotto.unita_base_gruppo is None else UnitaBase(prodotto.unita_base_gruppo)
        ),
        unita_base_attuale=prodotto.unita_base,
    )
    if isinstance(valori, CampoNonValido):
        return valori
    await session.execute(
        update(Product).where(Product.id == product_id, Product.user_id == user_id).values(**valori)
    )
    return True


async def correggi_formato(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    a_peso: bool,
    quantita: str,
    unita: str,
) -> bool | CampoNonValido:
    """Corregge il solo formato di un prodotto dell'utente, coi testi del dialogo della home.

    Passa da `leggi_correzione` e `correggi_prodotto` con nome, marca e attributi che il prodotto
    ha già: come ogni correzione lo porta a `rivisto`. `False` e `CampoNonValido` come lì; qui la
    quantità è obbligatoria, perché senza la correzione toglierebbe il formato."""
    prodotto = (
        await session.execute(
            select(Product.nome, Product.marca, Product.attributi)
            .where(Product.id == product_id, Product.user_id == user_id)
            .with_for_update()
        )
    ).one_or_none()
    if prodotto is None:
        return False
    if not a_peso and not quantita.strip():
        return CampoNonValido("Indica la quantità del formato.")
    vendita = UnitaDiVendita.PESO_VARIABILE if a_peso else UnitaDiVendita.PEZZO
    letta = leggi_correzione(
        CampiCorrezione(
            nome=prodotto.nome,
            marca=prodotto.marca or "",
            unita_di_vendita=vendita.value,
            pezzi="",
            quantita=quantita,
            unita=unita,
            attributi=tuple(prodotto.attributi),
            attributi_verificati=False,
        )
    )
    if isinstance(letta, CampoNonValido):
        return letta
    return await correggi_prodotto(
        session, user_id=user_id, product_id=product_id, correzione=letta
    )


# Rifiuta (ticket 17).


async def rifiuta_abbinamento(
    session: AsyncSession, *, user_id: uuid.UUID, alias_id: uuid.UUID
) -> bool:
    """Rifiuta l'abbinamento `alias_id` senza indicare quello giusto.

    L'alias diventa `rifiutato` e resta nel database (ADR 0014 punto 11): da lì il passo alias
    lo ignora e i candidati di quel testo in quella catena non ripropongono il suo prodotto
    (`catalogo.candidati_simili`). Le righe dell'utente con quel testo e quella catena, abbinate
    a quel prodotto, tornano da abbinare (`product_id` vuoto, `non_prodotto` falso) con la loro
    provenienza. Nessun `Job`: restano da abbinare finché l'utente non usa «riprova» sul loro
    scontrino. Il prodotto resta nel catalogo.

    `False` (nulla scritto) se l'alias non è dell'utente o non è più `auto`.
    """
    rifiutato = (
        await session.execute(
            update(ProductAlias)
            .where(ProductAlias.id == alias_id, _alias_in_revisione(user_id))
            .values(stato=StatoProvenienza.RIFIUTATO.value)
            .returning(ProductAlias.catena, ProductAlias.testo_grezzo, ProductAlias.product_id)
        )
    ).one_or_none()
    if rifiutato is None:
        return False
    await session.execute(
        update(ReceiptLine)
        .where(
            _righe_del_testo(user_id, catena=rifiutato.catena, testo_grezzo=rifiutato.testo_grezzo),
            ReceiptLine.product_id == rifiutato.product_id,
        )
        .values(product_id=None, non_prodotto=False)
    )
    return True


# Righe messe da parte ed «È un prodotto».


@dataclass(frozen=True, slots=True)
class RigaMessaDaParte:
    """Una riga che la regola del «non prodotto» ha messo da parte (`non_prodotto` vero), con ciò
    che serve all'utente per riconoscerla: testo come stampato, catena e data dello scontrino,
    quantità e prezzo."""

    id: uuid.UUID
    receipt_id: uuid.UUID
    testo_grezzo: str
    catena: str
    # Come stampata (senza fuso).
    data_ora: datetime
    quantita: Decimal
    prezzo: Decimal


LIMITE_MESSE_DA_PARTE = 100


async def righe_messe_da_parte(
    session: AsyncSession, *, user_id: uuid.UUID, limite: int = LIMITE_MESSE_DA_PARTE
) -> Sequence[RigaMessaDaParte]:
    """Le righe messe da parte dell'utente, dalle più recenti (data e ora dello scontrino), al più
    `limite`. Una query sola, con lo scontrino in join. Non sono elementi in revisione né righe
    da abbinare: nessun contatore della home le conta."""
    righe = await session.execute(
        select(
            ReceiptLine.id,
            ReceiptLine.receipt_id,
            ReceiptLine.testo_grezzo,
            Receipt.catena,
            Receipt.data_ora,
            ReceiptLine.quantita,
            ReceiptLine.prezzo,
        )
        .join(Receipt, (Receipt.id == ReceiptLine.receipt_id) & (Receipt.user_id == user_id))
        .where(ReceiptLine.user_id == user_id, ReceiptLine.non_prodotto.is_(True))
        .order_by(Receipt.data_ora.desc(), Receipt.id, ReceiptLine.id)
        .limit(limite)
    )
    return [RigaMessaDaParte(*riga) for riga in righe]


async def segna_come_prodotto(
    session: AsyncSession, *, user_id: uuid.UUID, receipt_line_id: uuid.UUID
) -> uuid.UUID | None:
    """«È un prodotto»: la riga messa da parte dell'utente torna da abbinare (`non_prodotto`
    falso) con `prodotto_forzato` vero, così il matching non la rimette da parte e la abbina coi
    passi normali. La sua provenienza non cambia.

    Restituisce l'id del suo scontrino, bloccato (`FOR UPDATE`) fino al commit prima di
    scrivere la riga, nello stesso ordine del matching (`catalogo.blocca_righe_da_abbinare`):
    chi chiama ci accoda il matching nella stessa transazione. `None` (nulla scritto) se la riga
    non è dell'utente o non è messa da parte.
    """
    messa_da_parte = (ReceiptLine.user_id == user_id) & ReceiptLine.non_prodotto.is_(True)
    receipt_id = await session.scalar(
        select(ReceiptLine.receipt_id).where(ReceiptLine.id == receipt_line_id, messa_da_parte)
    )
    if receipt_id is None:
        return None
    await session.execute(
        select(Receipt.id)
        .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
        .with_for_update()
    )
    return await session.scalar(
        update(ReceiptLine)
        .where(ReceiptLine.id == receipt_line_id, messa_da_parte)
        .values(non_prodotto=False, prodotto_forzato=True)
        .returning(ReceiptLine.receipt_id)
    )
