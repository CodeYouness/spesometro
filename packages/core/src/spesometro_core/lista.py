"""Lista ottimizzata come funzioni pure (SPEC §2.3; ADR 0005, 0006, 0024, 0026).

Catena abituale, prezzo di un gruppo in ogni catena (offerta, ultimo prezzo pagato, prezzo di
riferimento), offerte usabili (carta, multi-acquisto, prezzo anomalo, esclusioni alimentari),
scelta delle catene con la soglia di viaggio, scorta extra e spiegazione. Nessuna query e
nessun orologio: i dati li legge il pacchetto del database, il grafo li compone.
"""

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from itertools import combinations

from spesometro_core.enumerazioni import (
    Attributo,
    Catena,
    CondizioneOfferta,
    LivelloConfidenza,
    TipoDurata,
    TipoEsclusione,
    UnitaBase,
)
from spesometro_core.magazzino import FABBISOGNO_GIORNI, arrotonda_quantita
from spesometro_core.verdetto import (
    SCARTO_ANOMALO,
    Misura,
    OffertaDaGiudicare,
    prezzi_da_confrontare,
    serve_carta,
)

# Ordine stabile delle catene: parità, sezioni della lista, spiegazione.
ORDINE_CATENE = (Catena.LIDL, Catena.EUROSPIN, Catena.COOP, Catena.ALTRA)

# Catena abituale dedotta (Q1 del 5/12): più giorni di spesa negli ultimi 90 giorni.
GIORNI_PER_LA_CATENA_ABITUALE = 90

# Scorta extra (SPEC §2.3, Q7 del 5/12, ADR 0026): default nelle preferenze dell'utente.
SCORTA_SCONTO_MINIMO = Decimal("0.20")
SCORTA_BUDGET = Decimal("15")
SCORTA_GIORNI_EXTRA = FABBISOGNO_GIORNI  # altre 2 settimane
# `durata_stimata`: la durata tipica deve coprire il consumo con margine del 50%.
SCORTA_MARGINE_DURATA = Decimal("1.5")

_CENTESIMO = Decimal("0.01")


def _euro(valore: Decimal) -> Decimal:
    return valore.quantize(_CENTESIMO, ROUND_HALF_UP)


def _indice(catena: Catena) -> int:
    return ORDINE_CATENE.index(catena)


# --- Catena abituale ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CatenaAbituale:
    catena: Catena
    dedotta: bool  # False se scelta nelle preferenze


def catena_abituale(
    scelta: Catena | None,
    giorni_di_spesa: Iterable[tuple[date, Catena]],
    *,
    oggi: date,
) -> CatenaAbituale | None:
    """La catena scelta nelle preferenze; altrimenti quella con più giorni distinti di spesa
    negli ultimi 90 giorni (a parità la più recente, poi `ORDINE_CATENE`); senza spesa nei 90
    giorni quella dell'ultimo scontrino; senza scontrini `None`."""
    if scelta is not None:
        return CatenaAbituale(scelta, dedotta=False)
    giorni = set(giorni_di_spesa)
    if not giorni:
        return None
    inizio = oggi - timedelta(days=GIORNI_PER_LA_CATENA_ABITUALE)
    recenti = [(g, c) for g, c in giorni if inizio < g <= oggi]
    if not recenti:
        ultimo = max(giorni, key=lambda gc: (gc[0], -_indice(gc[1])))
        return CatenaAbituale(ultimo[1], dedotta=True)
    conteggio: dict[Catena, int] = {}
    ultimo_giorno: dict[Catena, date] = {}
    for g, c in recenti:
        conteggio[c] = conteggio.get(c, 0) + 1
        ultimo_giorno[c] = max(ultimo_giorno.get(c, g), g)
    migliore = max(conteggio, key=lambda c: (conteggio[c], ultimo_giorno[c], -_indice(c)))
    return CatenaAbituale(migliore, dedotta=True)


# --- Offerte usabili e prezzi in catena ---------------------------------------------------


class FontePrezzo(StrEnum):
    OFFERTA = "offerta"
    ULTIMO_PAGATO = "ultimo_pagato"
    RIFERIMENTO = "riferimento"


class MotivoScarto(StrEnum):
    """Perché un'offerta non entra nel calcolo della lista."""

    SERVE_CARTA = "serve_carta"
    MULTI_ACQUISTO = "multi_acquisto"
    ANOMALO = "anomalo"
    DA_VERIFICARE = "da_verificare"  # allergia con attributi non verificati (fail-closed)
    ESCLUSO = "escluso"  # attributo escluso dall'utente
    NON_CONFRONTABILE = "non_confrontabile"  # nessun prezzo nella misura del gruppo


@dataclass(frozen=True, slots=True)
class Esclusione:
    attributo: Attributo
    tipo: TipoEsclusione


@dataclass(frozen=True, slots=True)
class OffertaPerLista:
    """Un'offerta valida abbinata al gruppo, con quanto serve alla lista."""

    chiave: Hashable
    offerta: OffertaDaGiudicare
    quantita_minima: int | None = None
    limite_pezzi: int | None = None
    # Confezione nella `unità_base` del gruppo (kg o L), per il multi-acquisto; None se ignota.
    confezione_in_unita_base: Decimal | None = None
    # Attributi del prodotto dell'offerta, o l'unione di quelli dei prodotti del gruppo.
    attributi: frozenset[Attributo] = frozenset()
    attributi_verificati: bool = False


@dataclass(frozen=True, slots=True)
class PrezzoInCatena:
    prezzo: Decimal
    misura: Misura
    fonte: FontePrezzo
    offerta: Hashable | None = None  # chiave dell'offerta, se la fonte è un'offerta


def motivo_esclusione(
    offerta: OffertaPerLista, esclusioni: Iterable[Esclusione]
) -> MotivoScarto | None:
    """Esclusioni alimentari sull'offerta (SPEC §2.3): `allergia` fail-closed, `dieta` solo
    sull'attributo presente. Un attributo presente vince su «da verificare»."""
    esclusioni = list(esclusioni)
    if any(e.attributo in offerta.attributi for e in esclusioni):
        return MotivoScarto.ESCLUSO
    if not offerta.attributi_verificati and any(
        e.tipo is TipoEsclusione.ALLERGIA for e in esclusioni
    ):
        return MotivoScarto.DA_VERIFICARE
    return None


def prezzo_offerta(
    offerta: OffertaPerLista,
    *,
    unita_base: UnitaBase,
    misura: Misura,
    quantita: Decimal,
    riferimenti: Mapping[Misura, Decimal | None],
    carte_fedelta: Iterable[Catena],
    esclusioni: Iterable[Esclusione],
) -> tuple[Decimal | None, MotivoScarto | None]:
    """Il prezzo dell'offerta nella `misura` del gruppo, o il motivo per cui non si usa.

    Ordine: carta non dichiarata; multi-acquisto (mai sui gruppi al pezzo, ADR 0024; altrimenti
    solo se la quantità in lista arriva a `quantità_minima` confezioni); esclusioni; nessun
    prezzo nella misura; prezzo anomalo (≤ −80% sul riferimento in quella misura).
    """
    o = offerta.offerta
    if serve_carta(o, carte_fedelta):
        return None, MotivoScarto.SERVE_CARTA
    if o.condizione is CondizioneOfferta.MULTI_ACQUISTO:
        minimo = offerta.quantita_minima
        confezione = offerta.confezione_in_unita_base
        if (
            unita_base is UnitaBase.PEZZO
            or minimo is None
            or confezione is None
            or quantita < minimo * confezione
        ):
            return None, MotivoScarto.MULTI_ACQUISTO
    motivo = motivo_esclusione(offerta, esclusioni)
    if motivo is not None:
        return None, motivo
    prezzi = [p for p in prezzi_da_confrontare(o, unita_base) if p.misura is misura]
    if not prezzi:
        return None, MotivoScarto.NON_CONFRONTABILE
    prezzo = prezzi[0].prezzo
    riferimento = riferimenti.get(misura)
    if riferimento is not None and riferimento > 0 and prezzo / riferimento - 1 <= SCARTO_ANOMALO:
        return None, MotivoScarto.ANOMALO
    return prezzo, None


@dataclass(frozen=True, slots=True)
class GruppoPerLista:
    """Un gruppo del magazzino con i suoi prezzi; `quantita` 0 se non è in lista (serve solo
    alla scorta extra)."""

    group_id: Hashable
    nome: str
    unita_base: UnitaBase
    quantita: Decimal  # arrotondata, in `unità_base`
    offerte: Mapping[Catena, Sequence[OffertaPerLista]] = field(default_factory=dict)
    # Ultimo prezzo pagato per catena e misura (fonte scontrino, senza promo).
    ultimi_pagati: Mapping[Catena, Mapping[Misura, Decimal]] = field(default_factory=dict)
    # Prezzo di riferimento per misura (`verdetto.prezzo_di_riferimento`).
    riferimenti: Mapping[Misura, Decimal | None] = field(default_factory=dict)
    # Per la scorta extra.
    tipo_durata: TipoDurata = TipoDurata.NON_DEPERIBILE
    tasso_consumo: Decimal | None = None
    livello_confidenza: LivelloConfidenza = LivelloConfidenza.BASSA
    residuo: Decimal | None = None
    durata_tipica_giorni: int | None = None
    # `scadenza_reale`: giorni da oggi alla scadenza inserita a mano compresa; None senza data.
    giorni_alla_scadenza: int | None = None


def misura_del_gruppo(gruppo: GruppoPerLista, abituale: Catena) -> Misura | None:
    """La misura in cui si confrontano i prezzi del gruppo: quella del prezzo di riferimento,
    poi dell'ultimo pagato nell'abituale, poi nelle altre catene, poi delle offerte."""
    for m, r in gruppo.riferimenti.items():
        if r is not None and r > 0:
            return m
    for catena in (abituale, *ORDINE_CATENE):
        for m in gruppo.ultimi_pagati.get(catena, {}):
            return m
    for catena in (abituale, *ORDINE_CATENE):
        for o in gruppo.offerte.get(catena, ()):
            for p in prezzi_da_confrontare(o.offerta, gruppo.unita_base):
                return p.misura
    return None


@dataclass(frozen=True, slots=True)
class PrezziDelGruppo:
    misura: Misura | None
    per_catena: Mapping[Catena, PrezzoInCatena]
    # Motivi per cui offerte del gruppo non sono entrate (per i badge, es. «da verificare»).
    scarti: frozenset[MotivoScarto]


def prezzi_in_catena(
    gruppo: GruppoPerLista,
    *,
    abituale: Catena,
    carte_fedelta: Iterable[Catena],
    esclusioni: Iterable[Esclusione],
) -> PrezziDelGruppo:
    """Il prezzo del gruppo in ogni catena (ADR 0026 punto 2): l'offerta usabile più bassa,
    poi l'ultimo prezzo pagato lì, poi il prezzo di riferimento solo nell'abituale; tutto nella
    misura del gruppo."""
    carte, escl = list(carte_fedelta), list(esclusioni)
    misura = misura_del_gruppo(gruppo, abituale)
    if misura is None:
        return PrezziDelGruppo(None, {}, frozenset())
    per_catena: dict[Catena, PrezzoInCatena] = {}
    scarti: set[MotivoScarto] = set()
    for catena in ORDINE_CATENE:
        migliore: PrezzoInCatena | None = None
        for o in gruppo.offerte.get(catena, ()):
            prezzo, motivo = prezzo_offerta(
                o,
                unita_base=gruppo.unita_base,
                misura=misura,
                quantita=gruppo.quantita,
                riferimenti=gruppo.riferimenti,
                carte_fedelta=carte,
                esclusioni=escl,
            )
            if motivo is not None:
                scarti.add(motivo)
            elif prezzo is not None and (migliore is None or prezzo < migliore.prezzo):
                migliore = PrezzoInCatena(prezzo, misura, FontePrezzo.OFFERTA, o.chiave)
        if migliore is None:
            pagato = gruppo.ultimi_pagati.get(catena, {}).get(misura)
            if pagato is not None:
                migliore = PrezzoInCatena(pagato, misura, FontePrezzo.ULTIMO_PAGATO)
        if migliore is None and catena is abituale:
            riferimento = gruppo.riferimenti.get(misura)
            if riferimento is not None:
                migliore = PrezzoInCatena(riferimento, misura, FontePrezzo.RIFERIMENTO)
        if migliore is not None:
            per_catena[catena] = migliore
    return PrezziDelGruppo(misura, per_catena, frozenset(scarti))


# --- Soglia di viaggio --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Riga:
    group_id: Hashable
    nome: str
    unita_base: UnitaBase
    quantita: Decimal
    catena: Catena
    prezzo: PrezzoInCatena | None  # None: «prezzo sconosciuto»
    costo: Decimal | None
    scorta_extra: Decimal = Decimal(0)  # quantità in più compresa in `quantita`
    scarti: frozenset[MotivoScarto] = frozenset()


@dataclass(frozen=True, slots=True)
class Proposta:
    abituale: CatenaAbituale
    catene: tuple[Catena, ...]  # l'abituale per prima, poi `ORDINE_CATENE`
    righe: tuple[Riga, ...]
    risparmi: Mapping[Catena, Decimal]  # per catena aggiunta
    scartata: tuple[Catena, Decimal] | None  # migliore catena sotto soglia
    totale: Decimal  # righe con prezzo
    risparmio: Decimal  # somma di `risparmi` più il risparmio della scorta extra
    risparmio_scorta: Decimal = Decimal(0)
    spiegazione: tuple[str, ...] = ()
    un_solo_negozio: bool = False  # `max_negozi` = 1: nessun'altra catena valutata


def _costo(quantita: Decimal, prezzo: PrezzoInCatena) -> Decimal:
    return _euro(quantita * prezzo.prezzo)


def _assegna(
    quantita: Decimal, prezzi: Mapping[Catena, PrezzoInCatena], insieme: Sequence[Catena]
) -> Catena | None:
    """La catena dell'insieme dove il gruppo costa meno (insieme già in ordine: abituale prima)."""
    candidate = [c for c in insieme if c in prezzi]
    if not candidate:
        return None
    return min(candidate, key=lambda c: (_costo(quantita, prezzi[c]), insieme.index(c)))


def _ordina_insieme(abituale: Catena, altre: Iterable[Catena]) -> tuple[Catena, ...]:
    return (abituale, *sorted(altre, key=_indice))


@dataclass(frozen=True, slots=True)
class _Valutazione:
    insieme: tuple[Catena, ...]
    costo: Decimal  # sui gruppi con prezzo nell'abituale
    risparmi: dict[Catena, Decimal]


def _valuta(
    insieme: tuple[Catena, ...],
    gruppi: Sequence[tuple[GruppoPerLista, PrezziDelGruppo]],
) -> _Valutazione:
    abituale = insieme[0]
    costo = Decimal(0)
    risparmi = {c: Decimal(0) for c in insieme[1:]}
    for g, p in gruppi:
        if abituale not in p.per_catena:
            continue
        scelta = _assegna(g.quantita, p.per_catena, insieme)
        assert scelta is not None
        qui = _costo(g.quantita, p.per_catena[scelta])
        costo += qui
        if scelta is not abituale:
            risparmi[scelta] += _costo(g.quantita, p.per_catena[abituale]) - qui
    return _Valutazione(insieme, costo, risparmi)


def ottimizza(
    gruppi: Sequence[GruppoPerLista],
    *,
    abituale: CatenaAbituale,
    risparmio_minimo: Decimal,
    max_negozi: int,
    carte_fedelta: Iterable[Catena] = (),
    esclusioni: Iterable[Esclusione] = (),
) -> Proposta:
    """La lista divisa per catena con la soglia di viaggio (ADR 0026 punto 3), senza scorta
    extra. Solo i gruppi con `quantita` > 0."""
    carte, escl = list(carte_fedelta), list(esclusioni)
    base = abituale.catena
    in_lista = [g for g in gruppi if g.quantita > 0]
    prezzati = [
        (g, prezzi_in_catena(g, abituale=base, carte_fedelta=carte, esclusioni=escl))
        for g in in_lista
    ]
    con_prezzo = {c for _, p in prezzati for c in p.per_catena} - {base}
    altre = sorted(con_prezzo, key=_indice)
    valutazioni = [
        _valuta(_ordina_insieme(base, aggiunte), prezzati)
        for n in range(0, max(0, max_negozi - 1) + 1)
        for aggiunte in combinations(altre, n)
    ]
    valide = [v for v in valutazioni if all(r >= risparmio_minimo for r in v.risparmi.values())]
    scelta = min(valide, key=lambda v: (v.costo, len(v.insieme), [_indice(c) for c in v.insieme]))
    scartate = [
        (c, r)
        for v in valutazioni
        if len(v.insieme) == 2 and v not in valide
        for c, r in v.risparmi.items()
        if c not in scelta.insieme
    ]
    scartata = max(scartate, key=lambda cr: (cr[1], -_indice(cr[0])), default=None)
    righe = []
    for g, p in prezzati:
        catena = _assegna(g.quantita, p.per_catena, scelta.insieme) or base
        prezzo = p.per_catena.get(catena)
        righe.append(
            Riga(
                group_id=g.group_id,
                nome=g.nome,
                unita_base=g.unita_base,
                quantita=g.quantita,
                catena=catena,
                prezzo=prezzo,
                costo=None if prezzo is None else _costo(g.quantita, prezzo),
                scarti=p.scarti,
            )
        )
    proposta = Proposta(
        abituale=abituale,
        catene=scelta.insieme,
        righe=tuple(_in_ordine(righe, scelta.insieme)),
        risparmi={c: r for c, r in scelta.risparmi.items()},
        scartata=None if scartata is None or scartata[1] <= 0 else scartata,
        totale=sum((r.costo for r in righe if r.costo is not None), Decimal(0)),
        risparmio=sum(scelta.risparmi.values(), Decimal(0)),
        un_solo_negozio=max_negozi <= 1,
    )
    return replace(proposta, spiegazione=spiegazione(proposta, risparmio_minimo))


def _in_ordine(righe: Iterable[Riga], catene: Sequence[Catena]) -> list[Riga]:
    ordine = {c: i for i, c in enumerate(catene)}
    return sorted(
        righe,
        key=lambda r: (ordine.get(r.catena, len(ordine)), r.nome.casefold(), str(r.group_id)),
    )


# --- Scorta extra -------------------------------------------------------------------------


def _scorta_ammessa(g: GruppoPerLista, extra: Decimal) -> bool:
    """Regole per `tipo_durata` (SPEC §2.3, ADR 0026 punto 4, ADR 0029).

    `non_deperibile`: sempre. `durata_stimata`: confidenza almeno media (`media` o `alta`) e la
    durata tipica copre il consumo di quanto sarà in casa con margine del 50%. `scadenza_reale`:
    solo con la scadenza inserita a mano, se i giorni fino alla scadenza compresa coprono il
    consumo (senza margine); senza data nessuna scorta extra.
    """
    if g.tasso_consumo is None or g.tasso_consumo <= 0:
        return False
    if g.tipo_durata is TipoDurata.NON_DEPERIBILE:
        return True
    in_casa = (g.residuo or Decimal(0)) + g.quantita + extra
    giorni_per_consumare = in_casa / g.tasso_consumo
    if g.tipo_durata is TipoDurata.SCADENZA_REALE:
        if g.giorni_alla_scadenza is None:
            return False
        return Decimal(g.giorni_alla_scadenza) >= giorni_per_consumare
    if g.livello_confidenza is LivelloConfidenza.BASSA or g.durata_tipica_giorni is None:
        return False
    return Decimal(g.durata_tipica_giorni) >= SCORTA_MARGINE_DURATA * giorni_per_consumare


@dataclass(frozen=True, slots=True)
class _Candidata:
    gruppo: GruppoPerLista
    catena: Catena
    prezzo: PrezzoInCatena
    scarto: Decimal
    extra: Decimal
    costo: Decimal
    risparmio: Decimal


def aggiungi_scorta_extra(
    proposta: Proposta,
    gruppi: Sequence[GruppoPerLista],
    *,
    sconto_minimo: Decimal = SCORTA_SCONTO_MINIMO,
    budget: Decimal = SCORTA_BUDGET,
    risparmio_minimo: Decimal = Decimal(0),
    carte_fedelta: Iterable[Catena] = (),
    esclusioni: Iterable[Esclusione] = (),
    senza_scorta: Iterable[Hashable] = (),
) -> Proposta:
    """La scorta extra sulle offerte delle catene già nella lista, con scarto ≤ −`sconto_minimo`
    sul prezzo di riferimento nella stessa misura, entro `budget`; lo sconto più forte prima.
    Non cambia la scelta delle catene. I gruppi in `senza_scorta` (quantità decisa dall'utente o
    scorta tolta) restano come sono."""
    carte, escl = list(carte_fedelta), list(esclusioni)
    esclusi = set(senza_scorta)
    catena_della_riga = {r.group_id: r.catena for r in proposta.righe}
    candidate: list[_Candidata] = []
    for g in gruppi:
        if g.group_id in esclusi:
            continue
        misura = misura_del_gruppo(g, proposta.abituale.catena)
        riferimento = None if misura is None else g.riferimenti.get(misura)
        if misura is None or riferimento is None or riferimento <= 0:
            continue
        extra = (
            arrotonda_quantita(g.tasso_consumo * SCORTA_GIORNI_EXTRA, g.unita_base)
            if (g.tasso_consumo is not None and g.tasso_consumo > 0)
            else Decimal(0)
        )
        if extra <= 0:
            continue
        migliore: _Candidata | None = None
        for catena in proposta.catene:
            for o in g.offerte.get(catena, ()):
                prezzo, motivo = prezzo_offerta(
                    o,
                    unita_base=g.unita_base,
                    misura=misura,
                    quantita=g.quantita + extra,
                    riferimenti=g.riferimenti,
                    carte_fedelta=carte,
                    esclusioni=escl,
                )
                if prezzo is None or motivo is not None:
                    continue
                scarto = prezzo / riferimento - 1
                if scarto > -sconto_minimo:
                    continue
                quanto = extra
                if g.unita_base is UnitaBase.PEZZO and o.limite_pezzi is not None:
                    # Il limite è per scontrino: conta solo ciò che si compra già in quella catena.
                    gia = g.quantita if catena_della_riga.get(g.group_id) is catena else 0
                    quanto = min(quanto, Decimal(o.limite_pezzi) - gia)
                if quanto <= 0 or not _scorta_ammessa(g, quanto):
                    continue
                pic = PrezzoInCatena(prezzo, misura, FontePrezzo.OFFERTA, o.chiave)
                c = _Candidata(
                    g,
                    catena,
                    pic,
                    scarto,
                    quanto,
                    _costo(quanto, pic),
                    _euro(quanto * riferimento) - _costo(quanto, pic),
                )
                if migliore is None or c.scarto < migliore.scarto:
                    migliore = c
        if migliore is not None:
            candidate.append(migliore)
    candidate.sort(key=lambda c: (c.scarto, str(c.gruppo.group_id)))
    speso = Decimal(0)
    scelte: list[_Candidata] = []
    for c in candidate:
        if speso + c.costo <= budget:
            speso += c.costo
            scelte.append(c)
    if not scelte:
        return proposta
    righe = {r.group_id: r for r in proposta.righe}
    for c in scelte:
        g = c.gruppo
        esistente = righe.get(g.group_id)
        if esistente is not None and esistente.catena is c.catena:
            quantita = esistente.quantita + c.extra
            righe[g.group_id] = replace(
                esistente,
                quantita=quantita,
                prezzo=c.prezzo,
                costo=_costo(quantita, c.prezzo),
                scorta_extra=c.extra,
            )
        elif esistente is not None:
            # La riga sta in un'altra catena: la scorta extra è una riga a sé nella catena
            # dell'offerta, con la sola quantità in più.
            righe[(g.group_id, "scorta")] = Riga(
                g.group_id,
                g.nome,
                g.unita_base,
                c.extra,
                c.catena,
                c.prezzo,
                c.costo,
                scorta_extra=c.extra,
            )
        else:
            righe[g.group_id] = Riga(
                g.group_id,
                g.nome,
                g.unita_base,
                c.extra,
                c.catena,
                c.prezzo,
                c.costo,
                scorta_extra=c.extra,
            )
    nuove = _in_ordine(righe.values(), proposta.catene)
    risparmio_scorta = sum((c.risparmio for c in scelte), Decimal(0))
    aggiornata = replace(
        proposta,
        righe=tuple(nuove),
        totale=sum((r.costo for r in nuove if r.costo is not None), Decimal(0)),
        risparmio=sum(proposta.risparmi.values(), Decimal(0)) + risparmio_scorta,
        risparmio_scorta=risparmio_scorta,
    )
    return replace(aggiornata, spiegazione=spiegazione(aggiornata, risparmio_minimo))


# --- Spiegazione --------------------------------------------------------------------------

NOMI_CATENA = {
    Catena.LIDL: "Lidl",
    Catena.EUROSPIN: "Eurospin",
    Catena.COOP: "Coop",
    Catena.ALTRA: "altro negozio",
}


def euro_testo(valore: Decimal) -> str:
    """«6,40 €» con la virgola decimale."""
    return f"{_euro(valore):.2f} €".replace(".", ",")


def spiegazione(proposta: Proposta, risparmio_minimo: Decimal) -> tuple[str, ...]:
    """Il perché della divisione per catena, in frasi brevi e deterministiche."""
    a = proposta.abituale
    righe = [
        f"Parti da {NOMI_CATENA[a.catena]}: "
        + (
            "è dove fai più spesa negli ultimi 90 giorni."
            if a.dedotta
            else "è la tua catena abituale."
        )
    ]
    for c, r in proposta.risparmi.items():
        righe.append(
            f"Andando anche da {NOMI_CATENA[c]} risparmi {euro_testo(r)} "
            f"(soglia {euro_testo(risparmio_minimo)})."
        )
    if proposta.scartata is not None:
        c, r = proposta.scartata
        righe.append(
            f"{NOMI_CATENA[c].capitalize() if c is Catena.ALTRA else NOMI_CATENA[c]} "
            f"farebbe risparmiare solo {euro_testo(r)}, sotto la soglia di "
            f"{euro_testo(risparmio_minimo)}: non conviene il viaggio."
        )
    if not proposta.risparmi and proposta.scartata is None:
        if proposta.un_solo_negozio:
            righe.append("Un solo negozio, come nelle tue preferenze.")
        else:
            righe.append("Nessun'altra catena ha prezzi più bassi per quello che ti serve.")
    if proposta.risparmio_scorta > 0:
        righe.append(
            "La scorta extra sulle offerte forti ti fa risparmiare "
            f"{euro_testo(proposta.risparmio_scorta)}."
        )
    sconosciuti = sum(1 for r in proposta.righe if r.prezzo is None)
    if sconosciuti:
        righe.append(
            f"{sconosciuti} voce senza prezzo: resta nella catena abituale e non entra nel totale."
            if sconosciuti == 1
            else f"{sconosciuti} voci senza prezzo: restano nella catena abituale e non entrano "
            "nel totale."
        )
    return tuple(righe)


# --- Testo da copiare ---------------------------------------------------------------------


def _quantita_testo(quantita: Decimal, unita_base: UnitaBase) -> str:
    if unita_base is UnitaBase.PEZZO:
        n = int(quantita)
        return f"{n} {'pezzo' if n == 1 else 'pezzi'}"
    return f"{quantita.normalize():f} {unita_base.value}".replace(".", ",")


def lista_come_testo(proposta: Proposta) -> str:
    """La lista approvata come testo semplice, una sezione per catena."""
    blocchi = []
    for catena in proposta.catene:
        righe = [r for r in proposta.righe if r.catena is catena]
        if not righe:
            continue
        voci = [f"- {r.nome} {_quantita_testo(r.quantita, r.unita_base)}" for r in righe]
        blocchi.append("\n".join([NOMI_CATENA[catena].capitalize() + ":", *voci]))
    return "\n\n".join(blocchi)
