"""Metriche del simulatore (eval finale, ticket 05): quello che l'app ha detto contro la verità.

Funzioni pure: le famiglie (con la verità) si rigenerano da seme e `oggi`, gli esiti vengono
dalla corsa sul database.

- **Magazzino**: «probabilmente finito» contro «scorta vera ≤ 0» il giorno `oggi`, sui gruppi
  stimabili, per livello, accanto alla baseline «mai finito»; errore in giorni tra la fine
  stimata e quella vera ai livelli ≥ 1, e quota delle fini stimate entro ±3 giorni.
- **Verdetto**: sulle offerte dei gruppi comprati, quota con prezzo di riferimento; precision e
  recall di «conviene» contro uno scarto vero ≤ −10% sul prezzo che la famiglia paga di solito.
- **Carrello**: costo vero della proposta (prezzi veri di oggi nella catena scelta, offerte
  comprese) contro costo vero di tutto nell'abituale, con e senza soglia di viaggio.
"""

import statistics
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from spesometro_core.magazzino import StatoScorta
from spesometro_core.verdetto import Etichetta

from spesometro_eval.corsa_simulatore import EsitoFamiglia, PropostaLetta
from spesometro_eval.simulatore import Famiglia

# Etichette con un confronto col prezzo di riferimento.
CONFRONTATE = frozenset(
    {Etichetta.CONVIENE, Etichetta.NELLA_NORMA, Etichetta.NON_CONVIENE, Etichetta.ANOMALO}
)


GIORNI_DI_MARGINE = 3
"""Margine di «fine stimata giusta»: entro ±3 giorni dalla fine vera."""


def _quota(parte: int, totale: int) -> float | None:
    return parte / totale if totale else None


# --- Magazzino ----------------------------------------------------------------------------


@dataclass
class MetricheMagazzino:
    livello: str
    gruppi: int = 0
    non_stimabili: int = 0
    veri_positivi: int = 0  # finito per l'app e davvero
    falsi_positivi: int = 0  # finito per l'app, ma c'è ancora
    falsi_negativi: int = 0  # in casa per l'app, ma è finito
    veri_negativi: int = 0
    errori_giorni: list[int] = field(default_factory=list)

    @property
    def stimabili(self) -> int:
        return self.gruppi - self.non_stimabili

    @property
    def accuratezza(self) -> float | None:
        return _quota(self.veri_positivi + self.veri_negativi, self.stimabili)

    @property
    def precision(self) -> float | None:
        return _quota(self.veri_positivi, self.veri_positivi + self.falsi_positivi)

    @property
    def recall(self) -> float | None:
        return _quota(self.veri_positivi, self.veri_positivi + self.falsi_negativi)

    @property
    def errore_medio_giorni(self) -> float | None:
        return statistics.fmean(self.errori_giorni) if self.errori_giorni else None

    @property
    def accuratezza_mai_finito(self) -> float | None:
        """Baseline (rifiniture 13): un magazzino che dice sempre «in casa», sugli stessi gruppi
        stimabili; giusto quando il gruppo non è davvero finito."""
        return _quota(self.veri_negativi + self.falsi_positivi, self.stimabili)

    @property
    def fine_entro_3_giorni(self) -> float | None:
        """Quota delle fini stimate (livelli ≥ 1) a non più di 3 giorni dalla fine vera."""
        return _quota(
            sum(e <= GIORNI_DI_MARGINE for e in self.errori_giorni), len(self.errori_giorni)
        )


def metriche_magazzino(
    famiglie: Sequence[Famiglia], esiti: Sequence[EsitoFamiglia]
) -> list[MetricheMagazzino]:
    """Una riga per livello (0, 1, 2) e il totale."""
    per_livello = {k: MetricheMagazzino(str(k)) for k in (0, 1, 2)}
    totale = MetricheMagazzino("tutti")
    for f, e in zip(famiglie, esiti, strict=True):
        for v in e.magazzino:
            vero = f.verita.gruppi.get(v.group_id)
            if vero is None:
                continue
            for m in (per_livello[v.livello], totale):
                m.gruppi += 1
                if v.stato == StatoScorta.NON_STIMABILE.value:
                    m.non_stimabili += 1
                    continue
                finito = v.stato == StatoScorta.PROBABILMENTE_FINITO.value
                if finito and vero.finito:
                    m.veri_positivi += 1
                elif finito:
                    m.falsi_positivi += 1
                elif vero.finito:
                    m.falsi_negativi += 1
                else:
                    m.veri_negativi += 1
                if v.livello >= 1 and v.fine_stimata is not None:
                    m.errori_giorni.append(abs((v.fine_stimata - vero.fine).days))
    return [*per_livello.values(), totale]


# --- Verdetto -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VerdettoGiudicato:
    famiglia: int
    offer_id: uuid.UUID
    testo: str
    catena: str
    prezzo_unitario: Decimal
    riferimento: Decimal | None
    etichetta: str
    scarto_app: Decimal | None
    scarto_vero: Decimal
    conviene_davvero: bool

    @property
    def giusto(self) -> bool | None:
        """Solo per le etichette confrontate: «conviene» se e solo se conviene davvero."""
        if Etichetta(self.etichetta) not in CONFRONTATE:
            return None
        return (self.etichetta == Etichetta.CONVIENE.value) == self.conviene_davvero


@dataclass(frozen=True, slots=True)
class MetricheVerdetto:
    offerte: int  # sui gruppi comprati
    con_riferimento: int
    per_etichetta: dict[str, int]
    veri_positivi: int
    falsi_positivi: int
    falsi_negativi: int
    matrice: dict[tuple[str, bool], int]  # (etichetta, conviene davvero) → offerte
    giudicati: list[VerdettoGiudicato]

    @property
    def quota_con_riferimento(self) -> float | None:
        return _quota(self.con_riferimento, self.offerte)

    @property
    def precision(self) -> float | None:
        return _quota(self.veri_positivi, self.veri_positivi + self.falsi_positivi)

    @property
    def recall(self) -> float | None:
        return _quota(self.veri_positivi, self.veri_positivi + self.falsi_negativi)


def metriche_verdetto(
    famiglie: Sequence[Famiglia], esiti: Sequence[EsitoFamiglia]
) -> MetricheVerdetto:
    giudicati: list[VerdettoGiudicato] = []
    for f, e in zip(famiglie, esiti, strict=True):
        testi = {
            o.id: (o.testo_grezzo, v.catena.value) for v in f.scenario.volantini for o in v.offerte
        }
        for v in e.verdetti:
            vera = f.verita.offerte.get(v.offer_id)
            if vera is None or vera.scarto is None or v.etichetta is None:
                continue
            testo, catena = testi[v.offer_id]
            giudicati.append(
                VerdettoGiudicato(
                    famiglia=f.indice,
                    offer_id=v.offer_id,
                    testo=testo,
                    catena=catena,
                    prezzo_unitario=vera.prezzo_unitario,
                    riferimento=v.riferimento,
                    etichetta=v.etichetta,
                    scarto_app=v.scarto,
                    scarto_vero=vera.scarto,
                    conviene_davvero=vera.conviene,
                )
            )
    confrontati = [g for g in giudicati if Etichetta(g.etichetta) in CONFRONTATE]
    conviene = [g for g in confrontati if g.etichetta == Etichetta.CONVIENE.value]
    return MetricheVerdetto(
        offerte=len(giudicati),
        con_riferimento=len(confrontati),
        per_etichetta=dict(sorted(Counter(g.etichetta for g in giudicati).items())),
        veri_positivi=sum(g.conviene_davvero for g in conviene),
        falsi_positivi=sum(not g.conviene_davvero for g in conviene),
        falsi_negativi=sum(
            g.conviene_davvero and g.etichetta != Etichetta.CONVIENE.value for g in giudicati
        ),  # recall su tutte le offerte che convengono, anche senza riferimento
        matrice=dict(Counter((g.etichetta, g.conviene_davvero) for g in giudicati)),
        giudicati=giudicati,
    )


# --- Carrello -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CarrelloFamiglia:
    famiglia: int
    soglia: Decimal
    abituale_giusta: bool  # l'abituale dedotta dall'app è quella vera
    negozi: int
    # Costo vero di tutta la lista nell'abituale oggi; la scorta extra a prezzo pieno (senza
    # l'app la si comprerebbe più avanti, senza offerta).
    costo_abituale: Decimal
    costo_proposta: Decimal  # costo vero della proposta
    risparmio_dichiarato: Decimal

    @property
    def risparmio_vero(self) -> Decimal:
        return self.costo_abituale - self.costo_proposta


def carrello_famiglia(f: Famiglia, p: PropostaLetta) -> CarrelloFamiglia:
    v = f.verita
    costo_abituale = Decimal(0)
    costo_proposta = Decimal(0)
    for r in p.righe:
        if r.group_id not in v.gruppi:
            continue
        # La scorta extra, senza l'app, si comprerebbe più avanti a prezzo pieno nell'abituale.
        pieno = v.gruppi[r.group_id].prezzi[v.abituale]
        costo_abituale += (r.quantita - r.scorta_extra) * v.prezzo_vero(
            r.group_id, v.abituale
        ) + r.scorta_extra * pieno
        costo_proposta += r.quantita * v.prezzo_vero(r.group_id, r.catena)
    return CarrelloFamiglia(
        famiglia=f.indice,
        soglia=p.soglia,
        abituale_giusta=p.abituale is v.abituale,
        negozi=len(p.catene),
        costo_abituale=costo_abituale.quantize(Decimal("0.01")),
        costo_proposta=costo_proposta.quantize(Decimal("0.01")),
        risparmio_dichiarato=p.risparmio,
    )


@dataclass(frozen=True, slots=True)
class MetricheCarrello:
    soglia: Decimal
    famiglie: list[CarrelloFamiglia]

    @property
    def costo_abituale(self) -> Decimal:
        return sum((c.costo_abituale for c in self.famiglie), Decimal(0))

    @property
    def risparmio_vero(self) -> Decimal:
        return sum((c.risparmio_vero for c in self.famiglie), Decimal(0))

    @property
    def risparmio_dichiarato(self) -> Decimal:
        return sum((c.risparmio_dichiarato for c in self.famiglie), Decimal(0))

    @property
    def quota_risparmiata(self) -> float | None:
        if not self.costo_abituale:
            return None
        return float(self.risparmio_vero / self.costo_abituale)

    @property
    def con_altro_negozio(self) -> int:
        return sum(c.negozi > 1 for c in self.famiglie)

    @property
    def peggiori(self) -> int:
        """Famiglie per cui la proposta costa davvero più di tutto nell'abituale."""
        return sum(c.risparmio_vero < 0 for c in self.famiglie)


def metriche_carrello(
    famiglie: Sequence[Famiglia], esiti: Sequence[EsitoFamiglia]
) -> list[MetricheCarrello]:
    per_soglia: dict[Decimal, list[CarrelloFamiglia]] = {}
    for f, e in zip(famiglie, esiti, strict=True):
        for p in e.proposte:
            per_soglia.setdefault(p.soglia, []).append(carrello_famiglia(f, p))
    return [
        MetricheCarrello(soglia, righe)
        for soglia, righe in sorted(per_soglia.items(), reverse=True)
    ]
