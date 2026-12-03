"""Decisioni del matching come funzioni pure (SPEC §3.3; ADR 0010, 0014, 0021).

Quale passo risolve una riga, con quale confidenza, se il gruppo scelto dal modello è
ammissibile e quando due gruppi nuovi proposti sono lo stesso. Nessuna query e nessuna chiamata
al modello: il pacchetto del database raccoglie i candidati, il modello risponde, qui si decide.

Le due soglie stanno solo qui: calibrarle (ticket 21) è la modifica di due numeri.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from spesometro_core.enumerazioni import StatoProvenienza, UnitaBase, UnitaDiVendita
from spesometro_core.normalizzazione import RigaNormalizzata

# Soglie provvisorie (ADR 0021, punto 6), da calibrare sulla curva precision–soglia dell'eval.
SOGLIA_ALTA = Decimal("0.85")
SOGLIA_BASSA = Decimal("0.40")

# Candidati passati al modello nella zona grigia (SPEC §3.3 punto 4: «top-10»).
MASSIMO_CANDIDATI = 10

# Precisione della colonna `confidenza` della provenienza (`numeric(4,3)`).
_PRECISIONE_CONFIDENZA = Decimal("0.001")


class Passo(StrEnum):
    """Passo che ha risolto una riga. Nomi stabili: li usano il `risultato` del `Job` e l'eval."""

    NON_PRODOTTO = "non_prodotto"
    ALIAS = "alias"
    TRIGRAMMI = "trigrammi"
    MODELLO_CANDIDATI = "modello_candidati"
    MODELLO_NUOVO = "modello_nuovo"


@dataclass(frozen=True)
class Candidato:
    """Prodotto dell'utente simile alla riga, con la somiglianza a trigrammi (0–1)."""

    product_id: UUID
    somiglianza: Decimal

    @classmethod
    def da_trigrammi(cls, product_id: UUID, somiglianza: float) -> "Candidato":
        """Dal `real` di `pg_trgm` alla precisione della confidenza (`numeric(4,3)`).

        Senza arrotondare, 0,85 letto da Postgres o scritto come `float` cade appena sotto la
        soglia e lo stesso valore salvato nell'alias darebbe un passo diverso.
        """
        return cls(product_id, Decimal(somiglianza).quantize(_PRECISIONE_CONFIDENZA))


@dataclass(frozen=True)
class DecisionePasso:
    """Esito dei candidati: abbinata per trigrammi oppure da passare al modello.

    `product_id` e `confidenza` sono valorizzati solo per `Passo.TRIGRAMMI`.
    """

    passo: Passo
    product_id: UUID | None = None
    confidenza: Decimal | None = None


def confidenza_alias(stato: StatoProvenienza, confidenza: Decimal | None) -> Decimal:
    """Confidenza di un abbinamento per alias esatto (spec, passo 2).

    Un alias `rivisto` è una conferma umana: vale 1. Un alias `auto` porta la confidenza con cui
    è nato. Un alias `rifiutato` non abbina mai.
    """
    if stato is StatoProvenienza.RIVISTO:
        return Decimal(1)
    if stato is StatoProvenienza.RIFIUTATO:
        raise ValueError("un alias rifiutato non abbina")
    if confidenza is None:
        raise ValueError("un alias auto nasce sempre con la sua confidenza")
    return confidenza


def gruppo_ammissibile(*, unita_base_prodotto: UnitaBase, unita_base_gruppo: UnitaBase) -> bool:
    """Filtro dopo la risposta del modello: gruppo scelto e prodotto hanno la stessa `unità_base`.

    Il gruppo lo sceglie sempre il modello; il formato non è un criterio (marche e formati
    diversi dello stesso bisogno stanno nello stesso gruppo: SPEC §2.1, ADR 0005, ADR 0021
    punto 7). Se la `unità_base` non coincide la riga non è valida e resta da abbinare
    (ADR 0014 punto 9).
    """
    return unita_base_prodotto == unita_base_gruppo


def chiave_gruppo_nuovo(nome: str) -> str:
    """Chiave di confronto dei gruppi nuovi proposti dal modello nello stesso scontrino.

    Due gruppi nuovi con la stessa chiave, nello stesso blocco o in blocchi diversi, sono un solo
    gruppo. Contano solo lettere e cifre, senza maiuscole: spazi e punteggiatura non distinguono
    («Latte P.S. UHT» = «latte ps uht»).
    """
    return "".join(carattere for carattere in nome.casefold() if carattere.isalnum())


def riduci_candidati(trovati: Iterable[Candidato]) -> list[Candidato]:
    """Un candidato per prodotto, con la somiglianza più alta tra le sue fonti; i primi 10.

    Le fonti sono gli alias della stessa catena e il nome del `Product` (spec, passo 3). A pari
    somiglianza resta l'ordine in cui i prodotti sono stati trovati.
    """
    migliori: dict[UUID, Candidato] = {}
    for candidato in trovati:
        attuale = migliori.get(candidato.product_id)
        if attuale is None or candidato.somiglianza > attuale.somiglianza:
            migliori[candidato.product_id] = candidato
    ordinati = sorted(migliori.values(), key=lambda c: c.somiglianza, reverse=True)
    return ordinati[:MASSIMO_CANDIDATI]


def decidi_passo(
    candidati: Sequence[Candidato], *, automatici: Collection[UUID] | None = None
) -> DecisionePasso:
    """Sceglie il passo dalla somiglianza del primo candidato (SPEC §3.3 punto 4).

    Sopra la soglia alta la riga va al primo candidato, con la somiglianza come confidenza; tra
    bassa e alta decide il modello tra i candidati o «nuovo prodotto»; sotto la bassa, o senza
    candidati, il modello propone direttamente un prodotto nuovo.

    `automatici`: i candidati che si possono abbinare senza modello (`candidati_ammessi`);
    `None` vuol dire tutti. Il primo tra loro sopra la soglia alta abbina; un candidato sopra la
    soglia alta che non è tra loro vale come zona grigia.
    """
    if not candidati:
        return DecisionePasso(Passo.MODELLO_NUOVO)
    ammessi = [c for c in candidati if automatici is None or c.product_id in automatici]
    if ammessi:
        primo = max(ammessi, key=lambda c: c.somiglianza)
        if primo.somiglianza >= SOGLIA_ALTA:
            return DecisionePasso(Passo.TRIGRAMMI, primo.product_id, primo.somiglianza)
    if max(c.somiglianza for c in candidati) >= SOGLIA_BASSA:
        return DecisionePasso(Passo.MODELLO_CANDIDATI)
    return DecisionePasso(Passo.MODELLO_NUOVO)


# Compatibilità tra una riga e un prodotto già in catalogo. Il prezzo unitario di
# `price_observation` è prezzo / quantità per un prodotto a peso variabile e prezzo /
# (quantità × `dimensione_base`) per gli altri: una riga abbinata a un prodotto di natura o
# formato diversi dà un prezzo unitario sbagliato. Nel dubbio la riga resta da abbinare.


@dataclass(frozen=True)
class FormatoRiga:
    """Ciò che la riga dice di sé: se è a peso (quantità con decimali) e il formato stampato,
    se la regex l'ha letto (in `unita_base`; mai su una riga a peso)."""

    a_peso: bool
    unita_base: UnitaBase | None = None
    dimensione: Decimal | None = None


@dataclass(frozen=True)
class FormatoProdotto:
    """Natura e formato di un `Product` del catalogo."""

    peso_variabile: bool
    unita_base: UnitaBase | None
    dimensione_base: Decimal | None


def formato_della_riga(riga: RigaNormalizzata) -> FormatoRiga:
    if riga.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
        return FormatoRiga(a_peso=True)
    if riga.dimensione is None:
        return FormatoRiga(a_peso=False)
    return FormatoRiga(
        a_peso=False,
        unita_base=riga.dimensione.unita_base,
        dimensione=riga.dimensione.quantita_base,
    )


def compatibile_per_peso(riga: FormatoRiga, prodotto: FormatoProdotto) -> bool:
    """Una riga a peso va solo a un prodotto a peso variabile; una riga con un formato stampato
    è una confezione e non va mai a un prodotto a peso variabile. Una riga a quantità intera
    senza formato non lo dice: decide il prodotto (ADR 0021 punto 9)."""
    if riga.a_peso:
        return prodotto.peso_variabile
    if riga.dimensione is not None:
        return not prodotto.peso_variabile
    return True


def compatibile(riga: FormatoRiga, prodotto: FormatoProdotto) -> bool:
    """Compatibili per peso e per `unità_base`: la `unità_base` della riga (kg se a peso,
    quella del formato stampato) è quella del prodotto. Se una delle due non si sa, conta solo
    il peso. Un candidato incompatibile non va al modello e non si abbina."""
    if not compatibile_per_peso(riga, prodotto):
        return False
    unita_base = UnitaBase.KG if riga.a_peso else riga.unita_base
    return unita_base is None or prodotto.unita_base in (None, unita_base)


def stesso_formato(riga: FormatoRiga, prodotto: FormatoProdotto) -> bool:
    """Per l'abbinamento automatico per trigrammi: compatibili e, se la riga ha un formato
    stampato, stessa `unità_base` e stessa `dimensione_base` del prodotto («0,5 l» non va da
    solo al prodotto da 1 l anche se i testi si somigliano)."""
    if not compatibile(riga, prodotto):
        return False
    if riga.dimensione is None:
        return True
    return prodotto.unita_base == riga.unita_base and prodotto.dimensione_base == riga.dimensione


@dataclass(frozen=True)
class CandidatiAmmessi:
    compatibili: tuple[Candidato, ...]
    """I candidati compatibili (`compatibile`), in ordine: i soli che il modello riceve."""
    automatici: frozenset[UUID]
    """Tra i compatibili, quelli dello stesso formato (`stesso_formato`): i soli che si
    abbinano per somiglianza senza modello."""


def candidati_ammessi(
    candidati: Iterable[Candidato], riga: FormatoRiga, formati: Mapping[UUID, FormatoProdotto]
) -> CandidatiAmmessi:
    """I candidati a trigrammi filtrati per compatibilità con la riga. Un candidato senza formato
    in `formati` (prodotto non dell'utente) non è ammesso."""
    compatibili = tuple(
        c for c in candidati if c.product_id in formati and compatibile(riga, formati[c.product_id])
    )
    automatici = frozenset(
        c.product_id for c in compatibili if stesso_formato(riga, formati[c.product_id])
    )
    return CandidatiAmmessi(compatibili, automatici)
