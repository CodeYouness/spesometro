"""Famiglie simulate con verità nascosta (eval finale, ADR 0033).

Ogni famiglia è uno `Scenario` (lo stesso dataclass della demo, scritto nel database con lo
stesso scrittore) più una `Verita` che l'app non vede: consumo vero giorno per giorno, scorta
vera a `oggi`, prezzi veri per catena, scarto vero di ogni offerta. Le spese nascono dal
consumo: la famiglia compra quando la scorta vera scende sotto quanto le serve fino alla
prossima spesa in quella catena. Così si può misurare il magazzino («finito sì/no»), il
verdetto delle offerte e il risparmio del carrello contro la verità, senza dati reali (ADR 0011)
e senza modelli.

Funzione pura e deterministica: `random.Random` locale col seme della famiglia (mai il generatore
globale), id `uuid5` dal seme. Catalogo: i gruppi della demo (nomi generici, categorie vere).
"""

import math
import random
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from spesometro_core import Catena, UnitaBase, UnitaDiVendita
from spesometro_core.categorie import CATEGORIE
from spesometro_core.enumerazioni import CondizioneOfferta
from spesometro_core.normalizzazione import normalizza_riga
from spesometro_db.demo.scenario import (
    VOCI,
    Alias,
    Gruppo,
    Offerta,
    Preferenze,
    Prodotto,
    RigaScontrino,
    Scenario,
    Scontrino,
    Volantino,
    _offerta,
    _Voce,
    validita_dei_volantini,
)

NAMESPACE_SIMULATORE = uuid.UUID("5e6d0a7c-2f1b-5c3e-9d4a-51a051a051a0")
STORICO_GIORNI = 120
CATENE = (Catena.LIDL, Catena.EUROSPIN, Catena.COOP)
INSEGNA_COOP = "Coop"
# Scarto vero sotto cui un'offerta «conviene davvero» (stessa soglia dell'etichetta, ADR 0024).
SOGLIA_CONVIENE = Decimal("-0.10")

_CENTESIMO = Decimal("0.01")
_GRAMMO = Decimal("0.001")
_QUATTRO = Decimal("0.0001")
D = Decimal


def _euro(valore: Decimal) -> Decimal:
    return valore.quantize(_CENTESIMO, ROUND_HALF_UP)


# --- Dataclass ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VeritaGruppo:
    """Quello che l'app non vede di un gruppo comprato dalla famiglia."""

    group_id: uuid.UUID
    chiave: str
    unita_base: UnitaBase
    tasso: Decimal  # consumo medio vero, unità base al giorno
    negozio: Catena  # dove la famiglia lo compra di solito
    scorta: Decimal  # scorta vera all'inizio di `oggi`, unità base
    fine: date  # giorno in cui la scorta è finita (o finirà, al tasso medio)
    acquisti: int
    prezzi: dict[Catena, Decimal]  # prezzo vero a scaffale per unità base, per catena

    @property
    def finito(self) -> bool:
        return self.scorta <= 0

    @property
    def prezzo_abituale(self) -> Decimal:
        return self.prezzi[self.negozio]


@dataclass(frozen=True, slots=True)
class VeritaOfferta:
    offer_id: uuid.UUID
    group_id: uuid.UUID | None  # None: offerta su un gruppo che la famiglia non compra
    catena: Catena
    prezzo_unitario: Decimal  # per unità base del gruppo
    serve_carta: bool
    scarto: Decimal | None  # rispetto al prezzo abituale vero; None senza gruppo

    @property
    def conviene(self) -> bool:
        return self.scarto is not None and self.scarto <= SOGLIA_CONVIENE


@dataclass(frozen=True, slots=True)
class Verita:
    gruppi: dict[uuid.UUID, VeritaGruppo]
    offerte: dict[uuid.UUID, VeritaOfferta]
    abituale: Catena
    carte: tuple[Catena, ...]

    def prezzo_vero(self, group_id: uuid.UUID, catena: Catena) -> Decimal:
        """Il prezzo che la famiglia paga davvero in `catena` oggi, per unità base: l'offerta
        valida se c'è e la può usare (carta), altrimenti lo scaffale."""
        g = self.gruppi[group_id]
        prezzo = g.prezzi[catena]
        for o in self.offerte.values():
            usabile = not o.serve_carta or catena in self.carte
            if o.group_id == group_id and o.catena is catena and usabile:
                prezzo = min(prezzo, o.prezzo_unitario)
        return prezzo


@dataclass(frozen=True, slots=True)
class Famiglia:
    indice: int
    scenario: Scenario
    verita: Verita


# --- Generatore ---------------------------------------------------------------------------


@dataclass
class _Piano:
    voce: _Voce
    group_id: uuid.UUID
    product_id: uuid.UUID
    q_conf: Decimal  # unità base in una confezione (kg a peso variabile: peso medio)
    tasso: float
    negozio: Catena
    prezzi: dict[Catena, Decimal]  # per unità base
    scorta: float
    acquisti: int = 0
    fine_scorta: date | None = None  # primo giorno a scorta zero dopo l'ultimo acquisto


def _id(seme: int, indice: int, chiave: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE_SIMULATORE, f"{seme}/{indice}/{chiave}")


def _q_conf(v: _Voce) -> Decimal:
    if v.dimensione is not None:
        return v.dimensione[2]
    if v.peso_variabile:
        return v.quantita
    return D(1)


def _prezzo_unita_base(v: _Voce) -> Decimal:
    """Prezzo Lidl della demo per unità base (per kg a peso variabile, per pezzo, o la
    confezione divisa per la sua dimensione)."""
    if v.dimensione is not None:
        return v.prezzo / v.dimensione[2]
    return v.prezzo


def _giorni_di_spesa(rng: random.Random, primo: int, passo: tuple[int, int]) -> list[int]:
    """Giorni prima di `oggi` delle spese in una catena, dal più recente."""
    giorni, g = [], primo
    while g <= STORICO_GIORNI:
        giorni.append(g)
        g += rng.randint(*passo)
    return giorni


def _testo(v: _Voce, catena: Catena) -> str:
    return v.testi.get(catena) or v.nome_prodotto.upper()[:32]


def famiglie(seme: int, n: int, oggi: date) -> list[Famiglia]:
    """`n` famiglie simulate, deterministiche per `seme` e `oggi`."""
    return [_famiglia(seme, i, oggi) for i in range(n)]


def _famiglia(seme: int, indice: int, oggi: date) -> Famiglia:
    rng = random.Random(f"spesometro-simulatore/{seme}/{indice}")
    abituale = rng.choice(CATENE)
    possibili = [c for c in CATENE if c is not abituale]
    altre = rng.sample(possibili, rng.randint(1, min(2, len(possibili))))
    passi = {abituale: (6, 8), **{c: (21, 35) for c in altre}}
    spese: dict[int, Catena] = {}
    for c in [abituale, *altre]:
        primo = rng.randint(1, 7) if c is abituale else rng.randint(2, 30)
        for g in _giorni_di_spesa(rng, primo, passi[c]):
            spese.setdefault(g, c)  # un giorno, una catena: l'abituale prima
    gap = {c: sum(p) / 2 for c, p in passi.items()}

    scelte = rng.sample(VOCI, rng.randint(12, 25))
    fattori = {c: 1.0 if c is abituale else rng.uniform(0.85, 1.15) for c in CATENE}
    piani: list[_Piano] = []
    for v in scelte:
        q = _q_conf(v)
        raro = rng.random() < 0.15
        durata_confezione = rng.uniform(50, 150) if raro else rng.uniform(3, 30)
        negozio = abituale if not altre or rng.random() < 0.8 else rng.choice(altre)
        base = _prezzo_unita_base(v)
        prezzi = {
            c: (base * D(str(round(fattori[c] * rng.uniform(0.95, 1.05), 3)))).quantize(_QUATTRO)
            for c in CATENE
        }
        piani.append(
            _Piano(
                voce=v,
                group_id=_id(seme, indice, f"gruppo/{v.chiave}"),
                product_id=_id(seme, indice, f"prodotto/{v.chiave}"),
                q_conf=q,
                tasso=float(q) / durata_confezione,
                negozio=negozio,
                prezzi=prezzi,
                scorta=float(q) * rng.uniform(0, 1.5),
            )
        )

    inizio_vacanza = rng.randint(15, 100)
    durata_vacanza = rng.randint(14, 21)
    vacanza = (
        set(range(inizio_vacanza, inizio_vacanza + durata_vacanza)) if rng.random() < 0.5 else set()
    )
    righe: dict[int, list[RigaScontrino]] = {}
    for giorni_fa in range(STORICO_GIORNI, 0, -1):
        giorno = oggi - timedelta(days=giorni_fa)
        for p in piani:
            consumo = 0.0 if giorni_fa in vacanza else p.tasso * rng.uniform(0.7, 1.3)
            prima = p.scorta
            p.scorta = max(0.0, p.scorta - consumo)
            if prima > 0 and p.scorta <= 0 and p.fine_scorta is None:
                p.fine_scorta = giorno
        catena = spese.get(giorni_fa)
        if catena is None:
            continue
        for p in piani:
            if p.negozio is not catena or rng.random() < 0.15:  # a volte se ne dimentica
                continue
            # Quanto pensa che le serva fino alla prossima spesa: a occhio, spesso poco.
            serve = p.tasso * gap[catena] * rng.uniform(0.5, 1.1)
            if p.scorta >= serve:
                continue
            confezioni = max(
                1, min(8, math.ceil((serve + 2 * p.tasso - p.scorta) / float(p.q_conf)))
            )
            if rng.random() < 0.05:
                confezioni += 1  # scorta in più
            riga = _riga(seme, indice, p, catena, giorni_fa, confezioni, rng)
            righe.setdefault(giorni_fa, []).append(riga)
            p.scorta += float(_quantita_base(p, riga))
            p.acquisti += 1
            p.fine_scorta = None

    comprati = [p for p in piani if p.acquisti > 0]
    scontrini = [
        _scontrino(seme, indice, oggi, giorni_fa, spese[giorni_fa], r)
        for giorni_fa, r in sorted(righe.items(), reverse=True)
    ]
    volantini, verita_offerte = _volantini(
        seme, indice, oggi, rng, piani, comprati, abituale, altre
    )

    verita_gruppi = {}
    for p in comprati:
        scorta = D(str(round(p.scorta, 4)))
        if scorta <= 0:
            fine = p.fine_scorta or oggi
        else:
            fine = oggi + timedelta(days=math.ceil(p.scorta / p.tasso))
        verita_gruppi[p.group_id] = VeritaGruppo(
            group_id=p.group_id,
            chiave=p.voce.chiave,
            unita_base=p.voce.unita_base,
            tasso=D(str(round(p.tasso, 6))),
            negozio=p.negozio,
            scorta=max(scorta, D(0)),
            fine=fine,
            acquisti=p.acquisti,
            prezzi=p.prezzi,
        )
    scenario = Scenario(
        oggi=oggi,
        gruppi=tuple(_gruppo(p) for p in comprati),
        prodotti=tuple(_prodotto(p) for p in comprati),
        alias=tuple(a for p in comprati for a in _alias(seme, indice, p)),
        scontrini=tuple(scontrini),
        volantini=tuple(volantini),
        preferenze=Preferenze(
            catena_abituale=None,  # dedotta dagli scontrini, come per un utente nuovo
            carte_fedelta=(abituale,),
            insegna_coop=INSEGNA_COOP,
            risparmio_minimo_per_negozio=D(5),
            max_negozi=2,
            scorta_sconto_minimo=D("0.20"),
            scorta_budget=D(15),
        ),
        esclusioni=(),
    )
    verita = Verita(
        gruppi=verita_gruppi, offerte=verita_offerte, abituale=abituale, carte=(abituale,)
    )
    return Famiglia(indice=indice, scenario=scenario, verita=verita)


def _quantita_base(p: _Piano, riga: RigaScontrino) -> Decimal:
    if p.voce.peso_variabile or p.voce.dimensione is None:
        return riga.quantita
    return riga.quantita * p.q_conf


def _riga(
    seme: int,
    indice: int,
    p: _Piano,
    catena: Catena,
    giorni_fa: int,
    confezioni: int,
    rng: random.Random,
) -> RigaScontrino:
    oscillazione = D(str(round(rng.uniform(0.95, 1.05), 3)))
    prezzo_unita = p.prezzi[catena] * oscillazione
    if p.voce.peso_variabile:
        quantita = (p.q_conf * confezioni * D(str(round(rng.uniform(0.95, 1.05), 3)))).quantize(
            _GRAMMO
        )
        prezzo = _euro(prezzo_unita * quantita)
    else:
        quantita = D(confezioni)
        prezzo = _euro(prezzo_unita * p.q_conf * confezioni)
    return RigaScontrino(
        id=_id(seme, indice, f"riga/{p.voce.chiave}/{giorni_fa}"),
        product_id=p.product_id,
        testo_grezzo=_testo(p.voce, catena),
        quantita=quantita,
        prezzo=prezzo,
        sconto=D(0),
    )


def _scontrino(
    seme: int, indice: int, oggi: date, giorni_fa: int, catena: Catena, righe: list[RigaScontrino]
) -> Scontrino:
    return Scontrino(
        id=_id(seme, indice, f"scontrino/{giorni_fa}"),
        catena=catena,
        data_ora=datetime.combine(oggi - timedelta(days=giorni_fa), time(18, 0)),
        totale=sum((r.prezzo - r.sconto for r in righe), D(0)),
        righe=tuple(righe),
    )


def _gruppo(p: _Piano) -> Gruppo:
    durata = CATEGORIE[p.voce.categoria]
    return Gruppo(
        id=p.group_id,
        chiave=p.voce.chiave,
        nome=p.voce.nome_gruppo,
        categoria=p.voce.categoria,
        unita_base=p.voce.unita_base,
        formato_riferimento=None if p.voce.dimensione is None else p.voce.dimensione[2],
        tipo_durata=durata.tipo_durata,
        durata_tipica_giorni=durata.durata_tipica_giorni,
    )


def _prodotto(p: _Piano) -> Prodotto:
    v = p.voce
    return Prodotto(
        id=p.product_id,
        group_id=p.group_id,
        nome=v.nome_prodotto,
        unita_di_vendita=(
            UnitaDiVendita.PESO_VARIABILE if v.peso_variabile else UnitaDiVendita.PEZZO
        ),
        dimensione_originale_quantita=None if v.dimensione is None else v.dimensione[0],
        dimensione_originale_unita=None if v.dimensione is None else v.dimensione[1],
        dimensione_base=None if v.dimensione is None else v.dimensione[2],
        unita_base=v.unita_base,
        attributi=v.attributi,
        attributi_verificati=True,
        dimensione_stimata=False,
    )


def _alias(seme: int, indice: int, p: _Piano) -> list[Alias]:
    return [
        Alias(
            id=_id(seme, indice, f"alias/{p.voce.chiave}/{c.value}"),
            product_id=p.product_id,
            catena=c,
            testo_grezzo=_testo(p.voce, c),
            testo_normalizzato=normalizza_riga(_testo(p.voce, c), c, D(1)).testo,
        )
        for c in CATENE
    ]


def _volantini(
    seme: int,
    indice: int,
    oggi: date,
    rng: random.Random,
    piani: list[_Piano],
    comprati: list[_Piano],
    abituale: Catena,
    altre: list[Catena],
) -> tuple[list[Volantino], dict[uuid.UUID, VeritaOfferta]]:
    """Un volantino per catena frequentata, con offerte su gruppi comprati e no. Sconto vero
    tra −40% e +10% sul prezzo a scaffale di quella catena; un'offerta su dieci con la carta."""
    da, a = validita_dei_volantini(oggi)
    comprati_ids = {p.group_id for p in comprati}
    volantini, verita = [], {}
    for catena in [abituale, *altre]:
        candidati = rng.sample(piani, min(len(piani), rng.randint(6, 12)))
        offerte: list[Offerta] = []
        for k, p in enumerate(candidati):
            fattore = D(str(round(rng.uniform(0.60, 1.10), 3)))
            unitario = (p.prezzi[catena] * fattore).quantize(_QUATTRO)
            confezione = p.q_conf if p.voce.dimensione is not None else D(1)
            prezzo_conf = _euro(unitario * confezione)
            if prezzo_conf <= 0:
                continue
            carta = rng.random() < 0.1  # usabile solo nell'abituale (la carta della famiglia)
            unita_conf = p.voce.unita_base
            if p.voce.dimensione is None and not p.voce.peso_variabile:
                unita_conf = UnitaBase.PEZZO
            o = _offerta(
                catena,
                f"{k}",
                p.voce.nome_prodotto,
                str(prezzo_conf),
                gruppo=None,
                confezione=(str(confezione), unita_conf),
                barrato=str(_euro(p.prezzi[catena] * confezione)) if fattore < 1 else None,
                condizione=(
                    CondizioneOfferta.CARTA_FEDELTA if carta else CondizioneOfferta.NESSUNA
                ),
            )
            comprato = p.group_id in comprati_ids
            o = replace(
                o,
                id=_id(seme, indice, f"offerta/{catena.value}/{k}"),
                group_id=p.group_id if comprato else None,
            )
            offerte.append(o)
            prezzo_reale = prezzo_conf / confezione
            verita[o.id] = VeritaOfferta(
                offer_id=o.id,
                group_id=p.group_id if comprato else None,
                catena=catena,
                prezzo_unitario=prezzo_reale,
                serve_carta=carta,
                scarto=(prezzo_reale / p.prezzi[p.negozio] - 1).quantize(_QUATTRO)
                if comprato
                else None,
            )
        volantini.append(
            Volantino(
                id=_id(seme, indice, f"volantino/{catena.value}"),
                catena=catena,
                insegna=INSEGNA_COOP if catena is Catena.COOP else None,
                validita_da=da,
                validita_a=a,
                sha256=_id(seme, indice, f"sha/{catena.value}").hex * 2,
                offerte=tuple(offerte),
            )
        )
    return volantini, verita
