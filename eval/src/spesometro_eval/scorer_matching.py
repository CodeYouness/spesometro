"""Scorer del matching: funzioni pure, golden set e rigioco in, metriche fuori (ADR 0021).

**Misura a coppie.** Le etichette dell'annotazione e gli id del rigioco non si confrontano mai:
due righe sono «lo stesso prodotto» nell'annotazione se hanno la stessa etichetta di prodotto, nel
rigioco se hanno lo stesso id di prodotto (idem per il gruppo). Precision = coppie giuste su
coppie del rigioco, recall = coppie giuste su coppie dell'annotazione. Una riga senza etichetta
(«non prodotto») o senza id (non prodotto, da abbinare, senza predizione) non forma coppie da
quel lato.

Una riga annotata senza voce nel rigioco conta come errore: non forma coppie nel rigioco, e una
coppia «stesso gruppo sì/no» che la contiene è sbagliata.
"""

from collections import Counter, defaultdict
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from math import comb

from spesometro_core.decisione_matching import Passo

from spesometro_eval.caricamento import GoldenMatching
from spesometro_eval.modelli import EtichettaRiga, PredizioneMatching, RigaRigioco

type ChiaveRiga = tuple[str, int]
"""(scontrino, posizione della riga)."""

PASSI_SENZA_MODELLO = (Passo.NON_PRODOTTO, Passo.ALIAS, Passo.TRIGRAMMI)

GRIGLIA_SOGLIE = [Decimal(n) / 100 for n in range(5, 101, 5)]
"""Soglie della curva e delle proposte: da 0,05 a 1, a passi di 0,05."""

PRECISION_SOGLIA_ALTA = 0.95
"""Soglia alta proposta: la più bassa con questa precision sugli abbinamenti per somiglianza."""

QUOTA_SOGLIA_BASSA = 0.05
"""Soglia bassa proposta: la più alta sotto la quale il prodotto giusto è tra i primi 10
candidati in meno di questa quota delle righe (i prodotti nuovi non sono mancati)."""


def _coppie(gruppi: Counter[Hashable]) -> int:
    return sum(comb(n, 2) for n in gruppi.values())


@dataclass(frozen=True)
class MisuraCoppie:
    giuste: int
    """Coppie di righe unite sia nell'annotazione sia nel rigioco."""
    predette: int
    """Coppie di righe unite nel rigioco."""
    attese: int
    """Coppie di righe unite nell'annotazione."""

    @property
    def precision(self) -> float | None:
        return self.giuste / self.predette if self.predette else None

    @property
    def recall(self) -> float | None:
        return self.giuste / self.attese if self.attese else None

    @property
    def f1(self) -> float | None:
        """2·giuste / (predette + attese): nullo se un lato ha coppie e nessuna è giusta."""
        totale = self.predette + self.attese
        return 2 * self.giuste / totale if totale else None


def misura_a_coppie[K](
    attese: Mapping[K, str | None], predette: Mapping[K, str | None]
) -> MisuraCoppie:
    """Righe → etichetta attesa e id predetto; `None` (o assente) non forma coppie."""
    etichette = {k: e for k, e in attese.items() if e is not None}
    ids = {k: i for k, i in predette.items() if i is not None}
    congiunte = Counter((etichette[k], ids[k]) for k in etichette.keys() & ids.keys())
    return MisuraCoppie(
        giuste=_coppie(congiunte),
        predette=_coppie(Counter(ids.values())),
        attese=_coppie(Counter(etichette.values())),
    )


@dataclass(frozen=True)
class MetricheMatching:
    prodotto: MisuraCoppie
    gruppo: MisuraCoppie
    coppie_giuste: int
    coppie_totali: int
    valutate: int
    """Righe annotate con una voce nel rigioco."""
    annotate: int
    per_passo: Counter[Passo | None]
    """Righe valutate per passo che le ha risolte; `None`: rimaste da abbinare."""
    curva: list["PuntoCurva"]
    soglia_alta_proposta: Decimal | None
    sotto_soglia: list["PuntoSottoSoglia"]
    soglia_bassa_proposta: Decimal | None

    @property
    def accuracy_coppie(self) -> float | None:
        return self.coppie_giuste / self.coppie_totali if self.coppie_totali else None

    def quota(self, passo: Passo | None) -> float | None:
        """Quota delle righe annotate (non solo delle valutate) risolte da `passo`."""
        return self.per_passo[passo] / self.annotate if self.annotate else None

    @property
    def senza_modello(self) -> int:
        """Righe risolte da regola, alias o trigrammi (story 36)."""
        return sum(self.per_passo[p] for p in PASSI_SENZA_MODELLO)


def _coppia_giusta(a: RigaRigioco | None, b: RigaRigioco | None, stesso_gruppo: bool) -> bool:
    """Una riga senza predizione o senza gruppo rende la coppia sbagliata, sì o no che sia."""
    if a is None or b is None or a.gruppo is None or b.gruppo is None:
        return False
    return (a.gruppo == b.gruppo) == stesso_gruppo


@dataclass(frozen=True)
class _RigaAiTrigrammi:
    """Una riga arrivata ai candidati a trigrammi, vista con il prodotto giusto nel rigioco."""

    somiglianza: Decimal
    """Del primo candidato; 0 senza candidati."""
    primo_giusto: bool
    giusto_tra_i_candidati: bool
    """Falso per un prodotto nuovo: non poteva essere tra i candidati."""


def _righe_ai_trigrammi(
    annotate: Mapping[ChiaveRiga, EtichettaRiga], rigiocate: Sequence[RigaRigioco]
) -> list[_RigaAiTrigrammi]:
    """Righe non risolte per regola né per alias, con il loro prodotto giusto nel rigioco.

    Il prodotto giusto di una riga è quello che il rigioco ha dato alle righe precedenti (in
    ordine di rigioco) con la stessa etichetta di prodotto; se non ce ne sono il prodotto è
    nuovo e nessun candidato è giusto. Così si giudica un candidato senza confrontare etichette
    e id.
    """
    assegnati: dict[str, set[str]] = defaultdict(set)
    righe: list[_RigaAiTrigrammi] = []
    for r in rigiocate:
        etichetta = annotate[(r.scontrino, r.riga)].prodotto
        giusti = assegnati[etichetta] if etichetta is not None else set()
        if r.passo not in (Passo.NON_PRODOTTO, Passo.ALIAS):
            primo = max(r.candidati, key=lambda c: c.somiglianza, default=None)
            righe.append(
                _RigaAiTrigrammi(
                    somiglianza=primo.somiglianza if primo else Decimal(0),
                    primo_giusto=primo is not None and primo.prodotto in giusti,
                    giusto_tra_i_candidati=any(c.prodotto in giusti for c in r.candidati),
                )
            )
        if etichetta is not None and r.prodotto is not None:
            assegnati[etichetta].add(r.prodotto)
    return righe


@dataclass(frozen=True)
class PuntoCurva:
    """Righe il cui primo candidato ha somiglianza ≥ `soglia`, e quante col primo giusto."""

    soglia: Decimal
    righe: int
    giuste: int

    @property
    def precision(self) -> float | None:
        return self.giuste / self.righe if self.righe else None


def _curva(righe: Sequence[_RigaAiTrigrammi], griglia: Sequence[Decimal]) -> list[PuntoCurva]:
    punti = []
    for soglia in griglia:
        sopra = [r for r in righe if r.somiglianza >= soglia]
        punti.append(PuntoCurva(soglia, len(sopra), sum(r.primo_giusto for r in sopra)))
    return punti


def _soglia_alta(curva: Sequence[PuntoCurva]) -> Decimal | None:
    """La soglia più bassa con precision ≥ 0,95 sugli abbinamenti per somiglianza."""
    ammesse = [
        p.soglia for p in curva if p.precision is not None and p.precision >= PRECISION_SOGLIA_ALTA
    ]
    return min(ammesse, default=None)


@dataclass(frozen=True)
class PuntoSottoSoglia:
    """Righe il cui primo candidato ha somiglianza < `soglia`, e in quante il prodotto giusto
    era tra i primi 10 candidati: le righe che una soglia bassa a quel valore manderebbe al
    prodotto nuovo pur potendole abbinare."""

    soglia: Decimal
    righe: int
    trovabili: int

    @property
    def quota(self) -> float | None:
        return self.trovabili / self.righe if self.righe else None


def _sotto_soglia(
    righe: Sequence[_RigaAiTrigrammi], griglia: Sequence[Decimal]
) -> list[PuntoSottoSoglia]:
    punti = []
    for soglia in griglia:
        sotto = [r for r in righe if r.somiglianza < soglia]
        punti.append(
            PuntoSottoSoglia(soglia, len(sotto), sum(r.giusto_tra_i_candidati for r in sotto))
        )
    return punti


def _soglia_bassa(punti: Sequence[PuntoSottoSoglia]) -> Decimal | None:
    """La soglia più alta sotto la quale il prodotto giusto è tra i candidati in meno del 5%."""
    ammesse = [p.soglia for p in punti if p.quota is not None and p.quota < QUOTA_SOGLIA_BASSA]
    return max(ammesse, default=None)


def valuta_matching(
    golden: GoldenMatching,
    predizione: PredizioneMatching | None,
    griglia: Sequence[Decimal] = GRIGLIA_SOGLIE,
) -> MetricheMatching:
    """Golden set del matching e rigioco di un modello → metriche. `None`: nessun rigioco.

    `griglia`: le soglie su cui si calcolano la curva e le soglie proposte, in ordine crescente.
    """
    annotate = {(f.stem, e.riga): e for f, a in golden.annotazioni for e in a.righe}
    in_ordine = [
        r for r in (predizione.righe if predizione else []) if (r.scontrino, r.riga) in annotate
    ]
    rigiocate = {(r.scontrino, r.riga): r for r in in_ordine}
    ai_trigrammi = _righe_ai_trigrammi(annotate, in_ordine)
    curva = _curva(ai_trigrammi, griglia)
    sotto_soglia = _sotto_soglia(ai_trigrammi, griglia)
    giuste = sum(
        _coppia_giusta(
            rigiocate.get((c.a.scontrino, c.a.riga)),
            rigiocate.get((c.b.scontrino, c.b.riga)),
            c.stesso_gruppo,
        )
        for c in golden.coppie
    )
    return MetricheMatching(
        coppie_giuste=giuste,
        coppie_totali=len(golden.coppie),
        valutate=len(rigiocate),
        annotate=len(annotate),
        per_passo=Counter(r.passo for r in rigiocate.values()),
        curva=curva,
        soglia_alta_proposta=_soglia_alta(curva),
        sotto_soglia=sotto_soglia,
        soglia_bassa_proposta=_soglia_bassa(sotto_soglia),
        prodotto=misura_a_coppie(
            {k: e.prodotto for k, e in annotate.items()},
            {k: r.prodotto for k, r in rigiocate.items()},
        ),
        gruppo=misura_a_coppie(
            {k: e.gruppo for k, e in annotate.items()},
            {k: r.gruppo for k, r in rigiocate.items()},
        ),
    )


PASSI_AUTO_ACCETTATI = (Passo.ALIAS, Passo.TRIGRAMMI)
"""Auto-accettazione (SPEC §5): righe abbinate a un prodotto senza modello, per alias o per
trigrammi sopra la soglia alta. Il «non prodotto» per regola non conta."""


@dataclass
class PuntoNelTempo:
    """Uno scontrino del rigioco, in ordine di data: righe auto-accettate e quante giuste."""

    scontrino: str
    righe: int = 0
    auto: int = 0
    giuste: int = 0
    """Tra le `auto`: abbinate a un prodotto che il rigioco ha già dato a una riga precedente
    con la stessa etichetta."""

    @property
    def quota(self) -> float | None:
        return self.auto / self.righe if self.righe else None

    @property
    def precision(self) -> float | None:
        return self.giuste / self.auto if self.auto else None


def nel_tempo(golden: GoldenMatching, predizione: PredizioneMatching) -> list[PuntoNelTempo]:
    """Tasso di auto-accettazione scontrino dopo scontrino (SPEC §5): quanto il matching impara.

    Gli scontrini stanno nell'ordine del rigioco (per data); le righe non annotate si ignorano.
    """
    annotate = {(f.stem, e.riga): e for f, a in golden.annotazioni for e in a.righe}
    assegnati: dict[str, set[str]] = defaultdict(set)
    punti: dict[str, PuntoNelTempo] = {}
    for r in predizione.righe:
        etichetta = annotate.get((r.scontrino, r.riga))
        if etichetta is None:
            continue
        punto = punti.setdefault(r.scontrino, PuntoNelTempo(r.scontrino))
        punto.righe += 1
        if r.passo in PASSI_AUTO_ACCETTATI:
            punto.auto += 1
            prodotto = etichetta.prodotto
            punto.giuste += prodotto is not None and r.prodotto in assegnati[prodotto]
        if etichetta.prodotto is not None and r.prodotto is not None:
            assegnati[etichetta.prodotto].add(r.prodotto)
    return list(punti.values())
