"""Decisioni del matching come funzioni pure (SPEC §3.3; ADR 0010, 0014, 0021).

Quale passo risolve una riga, con quale confidenza, se il gruppo scelto dal modello è
ammissibile e quando due gruppi nuovi proposti sono lo stesso. Nessuna query e nessuna chiamata
al modello: il pacchetto del database raccoglie i candidati, il modello risponde, qui si decide.

Le due soglie stanno solo qui: calibrarle (ticket 21) è la modifica di due numeri.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from spesometro_core.enumerazioni import StatoProvenienza, UnitaBase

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


def decidi_passo(candidati: Sequence[Candidato]) -> DecisionePasso:
    """Sceglie il passo dalla somiglianza del primo candidato (SPEC §3.3 punto 4).

    Sopra la soglia alta la riga va al primo candidato, con la somiglianza come confidenza; tra
    bassa e alta decide il modello tra i candidati o «nuovo prodotto»; sotto la bassa, o senza
    candidati, il modello propone direttamente un prodotto nuovo.
    """
    if not candidati:
        return DecisionePasso(Passo.MODELLO_NUOVO)
    primo = max(candidati, key=lambda c: c.somiglianza)
    if primo.somiglianza >= SOGLIA_ALTA:
        return DecisionePasso(Passo.TRIGRAMMI, primo.product_id, primo.somiglianza)
    if primo.somiglianza >= SOGLIA_BASSA:
        return DecisionePasso(Passo.MODELLO_CANDIDATI)
    return DecisionePasso(Passo.MODELLO_NUOVO)
