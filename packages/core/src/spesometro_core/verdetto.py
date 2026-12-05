"""Verdetto sulle offerte come funzioni pure (SPEC §2.3; ADR 0006, 0024).

Prezzo di riferimento dalle osservazioni degli scontrini, prezzo dell'offerta da confrontare
(unitario o a confezione), etichetta con lo scarto, «il più basso tra le catene» e «abbinamento
da confermare». Nessuna query e nessun orologio: i dati li legge il pacchetto del database.
"""

from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from statistics import median

from spesometro_core.enumerazioni import (
    Catena,
    CondizioneOfferta,
    StatoProvenienza,
    UnitaBase,
    UnitaDiVendita,
)

# `soglie_dati` (SPEC §2.3, grilling del 5/12, ADR 0024): tutte le soglie del verdetto qui.
# Prezzo di riferimento: mediana delle righe dei 6 acquisti (giorni) più recenti, da 2 acquisti.
ACQUISTI_PER_PREZZO_DI_RIFERIMENTO = 2
ACQUISTI_NELLA_MEDIANA = 6
# Scarto = prezzo dell'offerta / prezzo di riferimento − 1.
SCARTO_CONVIENE = Decimal("-0.10")  # ≤ −10% → conviene
SCARTO_NELLA_NORMA = Decimal("0.05")  # ≤ +5% → nella norma; oltre → non conviene
SCARTO_ANOMALO = Decimal("-0.80")  # ≤ −80% → anomalo, si controlla l'abbinamento


class Etichetta(StrEnum):
    CONVIENE = "conviene"
    NELLA_NORMA = "nella_norma"
    NON_CONVIENE = "non_conviene"
    STORICO_INSUFFICIENTE = "storico_insufficiente"
    NON_CONFRONTABILE = "non_confrontabile"
    ANOMALO = "anomalo"
    # `multi_acquisto` su un gruppo al pezzo: solo lo sconto dichiarato.
    SOLO_SCONTO = "solo_sconto"
    # `carta_fedelta` di una catena di cui l'utente non ha dichiarato la carta.
    SERVE_CARTA = "serve_carta"


class Misura(StrEnum):
    """La misura di un prezzo: €/kg, €/L, € a pezzo o € a confezione (articolo venduto)."""

    KG = "kg"
    L = "L"
    PEZZO = "pezzo"
    CONFEZIONE = "confezione"


class Modo(StrEnum):
    """Come si confronta: prezzo per unità (€/kg, €/L, €/pezzo) o prezzo della confezione."""

    UNITARIO = "unitario"
    A_CONFEZIONE = "a_confezione"


@dataclass(frozen=True, slots=True)
class Osservazione:
    """Un prezzo pagato dalla vista `price_observation` (fonte scontrino, senza sconto)."""

    giorno: date
    prezzo_unitario: Decimal


@dataclass(frozen=True, slots=True)
class OffertaDaGiudicare:
    """I campi dell'`Offer` che servono al verdetto, con la catena del suo `Flyer`."""

    catena: Catena
    prezzo_unitario: Decimal | None
    unita: UnitaBase | None
    prezzo_confezione: Decimal | None
    condizione: CondizioneOfferta
    stato: StatoProvenienza


@dataclass(frozen=True, slots=True)
class PrezzoConfrontabile:
    prezzo: Decimal
    modo: Modo
    misura: Misura


@dataclass(frozen=True, slots=True)
class Verdetto:
    etichetta: Etichetta
    # Solo per conviene, nella norma, non conviene e anomalo.
    scarto: Decimal | None
    prezzo_confrontato: PrezzoConfrontabile | None
    prezzo_di_riferimento: Decimal | None
    abbinamento_da_confermare: bool


def prezzo_di_riferimento(osservazioni: Iterable[Osservazione]) -> Decimal | None:
    """Mediana dei prezzi dei 6 giorni d'acquisto più recenti; `None` sotto 2 giorni distinti.

    Un acquisto è un giorno (GLOSSARY): due righe dello stesso giorno entrano entrambe nella
    mediana ma contano come un acquisto solo. Le righe di reso (prezzo ≤ 0) non sono acquisti
    (ADR 0022 punto 9).
    """
    per_giorno: dict[date, list[Decimal]] = {}
    for o in osservazioni:
        if o.prezzo_unitario <= 0:
            continue
        per_giorno.setdefault(o.giorno, []).append(o.prezzo_unitario)
    if len(per_giorno) < ACQUISTI_PER_PREZZO_DI_RIFERIMENTO:
        return None
    recenti = sorted(per_giorno, reverse=True)[:ACQUISTI_NELLA_MEDIANA]
    return median(p for g in recenti for p in per_giorno[g])


def misura_pagata(
    unita_di_vendita: UnitaDiVendita, unita_base_prodotto: UnitaBase | None, ha_dimensione: bool
) -> Misura | None:
    """In che misura è il prezzo pagato di una riga di `price_observation` (ADR 0024): €/kg a peso
    variabile, a confezione per un prodotto al pezzo senza dimensione (0005), altrimenti l'unità
    del prodotto. Così il prezzo di riferimento non mescola €/kg, € a pezzo e € a confezione."""
    if unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
        return Misura.KG
    if not ha_dimensione:
        return Misura.CONFEZIONE if unita_base_prodotto is UnitaBase.PEZZO else None
    return None if unita_base_prodotto is None else Misura(unita_base_prodotto.value)


def prezzi_da_confrontare(
    offerta: OffertaDaGiudicare, unita_base_gruppo: UnitaBase
) -> list[PrezzoConfrontabile]:
    """I prezzi dell'offerta confrontabili con il gruppo, in ordine di preferenza.

    Gruppo in kg o L: il `prezzo_unitario` se l'offerta è nella stessa unità. Gruppo al pezzo:
    il `prezzo_unitario` se l'offerta è a pezzo (si usa se l'utente ha prezzi pagati a pezzo),
    poi il `prezzo_confezione` (confronto a confezione, ADR 0024: sullo scontrino una riga senza
    formato è un articolo venduto; un multipack si confronta intero).
    """
    if unita_base_gruppo is not UnitaBase.PEZZO:
        if offerta.unita is unita_base_gruppo and offerta.prezzo_unitario is not None:
            misura = Misura(unita_base_gruppo.value)
            return [PrezzoConfrontabile(offerta.prezzo_unitario, Modo.UNITARIO, misura)]
        return []
    prezzi = []
    if offerta.unita is UnitaBase.PEZZO and offerta.prezzo_unitario is not None:
        prezzi.append(PrezzoConfrontabile(offerta.prezzo_unitario, Modo.UNITARIO, Misura.PEZZO))
    if offerta.prezzo_confezione is not None:
        prezzi.append(
            PrezzoConfrontabile(offerta.prezzo_confezione, Modo.A_CONFEZIONE, Misura.CONFEZIONE)
        )
    return prezzi


def etichetta_per_scarto(scarto: Decimal) -> Etichetta:
    if scarto <= SCARTO_ANOMALO:
        return Etichetta.ANOMALO
    if scarto <= SCARTO_CONVIENE:
        return Etichetta.CONVIENE
    if scarto <= SCARTO_NELLA_NORMA:
        return Etichetta.NELLA_NORMA
    return Etichetta.NON_CONVIENE


def serve_carta(offerta: OffertaDaGiudicare, carte_fedelta: Iterable[Catena]) -> bool:
    return offerta.condizione is CondizioneOfferta.CARTA_FEDELTA and (
        offerta.catena not in set(carte_fedelta)
    )


def escluso_dal_confronto(offerta: OffertaDaGiudicare, carte_fedelta: Iterable[Catena]) -> bool:
    """Fuori da «il più basso tra le catene»: carta non dichiarata o multi-acquisto."""
    return offerta.condizione is CondizioneOfferta.MULTI_ACQUISTO or serve_carta(
        offerta, carte_fedelta
    )


def verdetto(
    offerta: OffertaDaGiudicare,
    *,
    unita_base_gruppo: UnitaBase,
    riferimenti: Mapping[Misura, Decimal | None],
    carte_fedelta: Iterable[Catena],
) -> Verdetto:
    """Il verdetto su un'offerta abbinata a un gruppo, con le regole nell'ordine della spec.

    `riferimenti` è il prezzo di riferimento del gruppo per ogni misura in cui l'utente l'ha
    pagato. Si usa il primo prezzo dell'offerta che ha un riferimento nella sua misura. Senza
    nessun riferimento nel gruppo: «storico insufficiente»; con riferimenti solo in altre misure:
    «non confrontabile».
    """
    da_confermare = offerta.stato is StatoProvenienza.AUTO
    prezzi = prezzi_da_confrontare(offerta, unita_base_gruppo)
    primo = prezzi[0] if prezzi else None

    def senza_scarto(etichetta: Etichetta) -> Verdetto:
        return Verdetto(etichetta, None, primo, None, da_confermare)

    if (
        offerta.condizione is CondizioneOfferta.MULTI_ACQUISTO
        and unita_base_gruppo is UnitaBase.PEZZO
    ):
        return senza_scarto(Etichetta.SOLO_SCONTO)
    if serve_carta(offerta, carte_fedelta):
        return senza_scarto(Etichetta.SERVE_CARTA)
    for prezzo in prezzi:
        riferimento = riferimenti.get(prezzo.misura)
        if riferimento is not None and riferimento > 0:
            scarto = prezzo.prezzo / riferimento - 1
            return Verdetto(
                etichetta_per_scarto(scarto), scarto, prezzo, riferimento, da_confermare
            )
    if any(r is not None and r > 0 for r in riferimenti.values()):
        return senza_scarto(Etichetta.NON_CONFRONTABILE)
    return senza_scarto(Etichetta.STORICO_INSUFFICIENTE)


@dataclass(frozen=True, slots=True)
class OffertaNelConfronto:
    """Un'offerta valida per il confronto tra catene: chiave libera (di solito l'id)."""

    chiave: Hashable
    group_id: Hashable
    catena: Catena
    prezzo_unitario: Decimal | None
    unita: UnitaBase | None
    # Carta non dichiarata o multi-acquisto: prezzo che chi compra un pezzo non paga.
    escluso: bool


def piu_basse_tra_le_catene(offerte: Sequence[OffertaNelConfronto]) -> set[Hashable]:
    """Le chiavi delle offerte col `prezzo_unitario` minimo del loro gruppo e della loro unità,
    solo se nello stesso confronto c'è almeno un'altra catena. Pari merito inclusi; le offerte
    con carta non dichiarata o multi-acquisto non partecipano."""
    confronti: dict[tuple[Hashable, UnitaBase], list[OffertaNelConfronto]] = {}
    for o in offerte:
        if o.prezzo_unitario is None or o.unita is None or o.escluso:
            continue
        confronti.setdefault((o.group_id, o.unita), []).append(o)
    piu_basse: set[Hashable] = set()
    for gruppo in confronti.values():
        if len({o.catena for o in gruppo}) < 2:
            continue
        minimo = min(o.prezzo_unitario for o in gruppo if o.prezzo_unitario is not None)
        piu_basse |= {o.chiave for o in gruppo if o.prezzo_unitario == minimo}
    return piu_basse


# «Le offerte che ti riguardano» in home (SPEC §2.3, Q10 del 5/12).
OFFERTE_IN_HOME = 10


def offerte_per_la_home[T](
    voci: Iterable[T],
    *,
    verdetto_di: Callable[[T], Verdetto | None],
    sconto_di: Callable[[T], Decimal | None],
    massimo: int = OFFERTE_IN_HOME,
) -> list[T]:
    """Prima le «conviene» dal risparmio più grande, poi le «storico insufficiente» dallo sconto
    dichiarato più alto (senza sconto in fondo); tutte le altre etichette fuori. Ordine stabile
    a pari merito."""
    convengono: list[tuple[Decimal, T]] = []
    senza_storico: list[tuple[Decimal, T]] = []
    for voce in voci:
        v = verdetto_di(voce)
        if v is None:
            continue
        if v.etichetta is Etichetta.CONVIENE and v.scarto is not None:
            convengono.append((v.scarto, voce))
        elif v.etichetta is Etichetta.STORICO_INSUFFICIENTE:
            senza_storico.append((-(sconto_di(voce) or Decimal(0)), voce))
    convengono.sort(key=lambda c: c[0])
    senza_storico.sort(key=lambda c: c[0])
    return [voce for _, voce in convengono + senza_storico][:massimo]
