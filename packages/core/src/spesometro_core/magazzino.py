"""Magazzino ai livelli 0–2 come funzioni pure (SPEC §2.2; ADR 0005, 0009, 0022, 0029).

Dalle righe abbinate di un `ProductGroup` si ricavano gli acquisti (un giorno = un acquisto,
quantità sommate in `unità_base`) e da acquisti, feedback dell'utente e scadenza inserita a
mano la stima scritta in `InventoryItem`. Nessuna query e nessun orologio: righe e feedback li
legge il pacchetto del database.
"""

import itertools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.enumerazioni import (
    LivelloConfidenza,
    TipoDurata,
    TipoFeedback,
    UnitaBase,
    UnitaDiVendita,
)

# `scadenza_reale` senza data inserita a mano: ADR 0022, punto 2. Con la data, al livello 0 la
# durata va dall'ultimo acquisto alla scadenza compresa (ADR 0029, punto 4).
DURATA_SCADENZA_REALE_GIORNI = 3
# Durata di ripiego: quella di `CATEGORIE[Categoria.ALTRO]` (30), non un numero ripetuto qui.

# Lista (SPEC §2.3): entra ciò che finisce entro l'orizzonte, con la quantità per il fabbisogno.
ORIZZONTE_LISTA_GIORNI = 7
FABBISOGNO_GIORNI = 14
# Nei giorni 0, 1, 2 dall'ultimo acquisto un gruppo entra in lista solo se già «probabilmente
# finito» (decisione del 3/12, ADR 0022 punto 4): niente latte o pane in lista appena comprati.
GIORNI_DI_ATTESA_DOPO_L_ACQUISTO = 3
# Il livello 1 vuole almeno 2 acquisti e almeno questi giorni tra il primo e l'ultimo (decisione
# di Youness, revisione di magazzino-lista): 9 L sabato e 9 L domenica non sono 9 L al giorno.
# Sotto, gli acquisti valgono come uno solo, al livello 0.
GIORNI_MINIMI_PER_IL_TASSO = 7
# `soglie_dati` (SPEC §2.3, decisione del 3/12): sotto questo numero di acquisti del gruppo la
# stima del consumo è «stima provvisoria» (livello 0, e livello 1 con 2 acquisti).
ACQUISTI_PER_STIMA_DEL_CONSUMO = 3
# Lotto (ADR 0029, punto 3): acquisti a meno di questi giorni dal primo giorno del lotto
# precedente si sommano a quel lotto. Sabato e lunedì sono una spesa sola nei consumi osservati.
GIORNI_DEL_LOTTO = 3
# «Ne ho ancora» il giorno d: il lotto durava almeno fino a d + 7 (consumo q / (g + 7)), e il
# gruppo resta in casa e fuori dalla lista fino a d + 7 escluso (ADR 0029, punto 2).
GIORNI_DI_NE_HO_ANCORA = 7
# Livello 2 (SPEC §2.2, ADR 0029 punto 3): almeno questi acquisti (in almeno
# `GIORNI_MINIMI_PER_IL_TASSO` giorni) oppure almeno questi feedback contabili.
ACQUISTI_PER_IL_LIVELLO_2 = 4
FEEDBACK_PER_IL_LIVELLO_2 = 2
# Peso del consumo osservato nella media mobile esponenziale (livello 2) e nella media col tasso
# degli acquisti (livello 1 con un feedback): tasso = α × osservato + (1 − α) × tasso.
ALFA_MEDIA_ESPONENZIALE = Decimal("0.3")
# Errore di rappresentazione del tasso: è una divisione spesso periodica (1/3, 1/7 L al giorno)
# e `inventory_item` lo salva a 4 decimali, cioè con un errore fino a 0,00005 al giorno. Prima
# di ogni arrotondamento per eccesso (giorno di fine, ingresso in lista, pezzi) la quantità si
# porta al centesimo: per meno di 100 giorni l'errore resta sotto il mezzo centesimo e sparisce.
# Così 1 − 3 × 0,3333 = 0,0001 L è finito, e 14 × 0,1429 = 2,0006 pezzi sono 2, non 3.
TOLLERANZA_DEL_TASSO = Decimal("0.01")
# Quantità mostrate (decisione 5 del 3/12): kg e L a un decimale, `pezzo` all'intero.
_UN_DECIMALE = Decimal("0.1")
_UN_PEZZO = Decimal(1)
# kg e L passano prima per la scala di `quantita_ultimo_acquisto` (0,001): toglie il resto della
# divisione (0,2499…9 è 0,25, quindi 0,3) senza spostare il decimale come farebbe il centesimo
# (0,846 portato a 0,85 diventerebbe 0,9).
_SCALA_DELLA_QUANTITA = Decimal("0.001")


def _senza_errore(quantita: Decimal) -> Decimal:
    """`quantita` al centesimo (`TOLLERANZA_DEL_TASSO`), metà per eccesso."""
    return quantita.quantize(TOLLERANZA_DEL_TASSO, ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class RigaAcquistata:
    """Una riga di scontrino abbinata a un prodotto del gruppo, coi formati che servono."""

    quantita: Decimal  # `ReceiptLine.quantita` (pezzi o kg)
    unita_di_vendita: UnitaDiVendita  # del `Product`
    dimensione_base: Decimal | None  # del `Product`
    unita_base_prodotto: UnitaBase | None  # del `Product`
    unita_base_gruppo: UnitaBase  # del `ProductGroup`


def quantita_in_unita_base(riga: RigaAcquistata) -> Decimal | None:
    """Quantità della riga in `unità_base` del gruppo; `None` se la riga non conta.

    Righe senza prodotto, «non prodotto», resi (prezzo negativo) e prodotti senza gruppo li
    esclude la query.
    """
    if riga.quantita <= 0 or riga.unita_base_prodotto not in (None, riga.unita_base_gruppo):
        return None
    if riga.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
        return riga.quantita
    if riga.dimensione_base is not None:
        return riga.quantita * riga.dimensione_base
    if riga.unita_base_gruppo is UnitaBase.PEZZO:
        return riga.quantita
    return None


@dataclass(frozen=True, slots=True)
class Acquisto:
    """Un giorno con almeno una riga valida del gruppo (GLOSSARY, «Acquisto»)."""

    giorno: date
    quantita: Decimal  # in `unità_base` del gruppo, > 0


def acquisti_per_giorno(righe: Iterable[tuple[date, Decimal]]) -> tuple[Acquisto, ...]:
    """Somma le quantità dello stesso giorno, anche di scontrini e catene diversi.

    Il giorno è la data di `receipt.data_ora`, già ora italiana come stampata.
    """
    per_giorno: dict[date, Decimal] = {}
    for giorno, quantita in righe:
        per_giorno[giorno] = per_giorno.get(giorno, Decimal(0)) + quantita
    return tuple(Acquisto(giorno, per_giorno[giorno]) for giorno in sorted(per_giorno))


@dataclass(frozen=True, slots=True)
class GruppoDaStimare:
    """Del `ProductGroup`, quanto serve alla stima."""

    tipo_durata: TipoDurata
    durata_tipica_giorni: int | None
    categoria: str | None  # testo come in `product_group`; può essere fuori lista


def durata_livello_0(gruppo: GruppoDaStimare) -> int | None:
    """Giorni dopo l'ultimo acquisto in cui il gruppo è ancora «in casa» al livello 0.

    `None` per `non_deperibile`: «consumo non ancora stimabile», mai finito.
    """
    if gruppo.tipo_durata is TipoDurata.NON_DEPERIBILE:
        return None
    if gruppo.tipo_durata is TipoDurata.SCADENZA_REALE:
        return DURATA_SCADENZA_REALE_GIORNI
    if gruppo.durata_tipica_giorni is not None:
        return gruppo.durata_tipica_giorni
    if gruppo.categoria in Categoria:
        durata = CATEGORIE[Categoria(gruppo.categoria)].durata_tipica_giorni
        if durata is not None:
            return durata
    # Categoria mancante, fuori lista o senza durata tipica (decisione 3 del 3/12): `altro`.
    return CATEGORIE[Categoria.ALTRO].durata_tipica_giorni


@dataclass(frozen=True, slots=True)
class Feedback:
    """Un feedback dell'utente su un gruppo (`inventory_feedback`, ADR 0029 punto 1)."""

    giorno: date  # giorno in Italia in cui l'utente l'ha dato
    tipo: TipoFeedback


@dataclass(frozen=True, slots=True)
class Lotto:
    """Acquisti a meno di `GIORNI_DEL_LOTTO` giorni dal primo del lotto, sommati (ADR 0029)."""

    acquisti: tuple[Acquisto, ...]  # in ordine di giorno, almeno uno

    @property
    def primo_giorno(self) -> date:
        return self.acquisti[0].giorno

    @property
    def quantita(self) -> Decimal:
        return sum((a.quantita for a in self.acquisti), Decimal(0))

    def quantita_prima_del(self, giorno: date) -> Decimal:
        """Quantità degli acquisti del lotto con giorno < `giorno`."""
        return sum((a.quantita for a in self.acquisti if a.giorno < giorno), Decimal(0))


def lotti(acquisti: Sequence[Acquisto]) -> tuple[Lotto, ...]:
    """Raggruppa gli acquisti di `acquisti_per_giorno` (giorni distinti, in ordine) in lotti.

    Un acquisto a meno di `GIORNI_DEL_LOTTO` giorni dal *primo* giorno del lotto in corso si
    somma a quel lotto; altrimenti ne apre uno nuovo. Sabato, domenica e lunedì sono un lotto;
    sabato, lunedì e mercoledì sono due (mercoledì è a 4 giorni da sabato).
    """
    gruppi: list[list[Acquisto]] = []
    for acquisto in acquisti:
        if gruppi and (acquisto.giorno - gruppi[-1][0].giorno).days < GIORNI_DEL_LOTTO:
            gruppi[-1].append(acquisto)
        else:
            gruppi.append([acquisto])
    return tuple(Lotto(tuple(g)) for g in gruppi)


@dataclass(frozen=True, slots=True)
class ConsumoOsservato:
    """Un consumo misurato, in `unità_base`/giorno, datato al giorno in cui si osserva."""

    giorno: date
    tasso: Decimal


def _lotto_del_feedback(lotti_: Sequence[Lotto], giorno: date) -> Lotto | None:
    """L'ultimo lotto col primo giorno < `giorno`; `None` se nessun acquisto precede il feedback
    (un acquisto lo stesso giorno non conta: il feedback riguarda la scorta comprata prima)."""
    trovato = None
    for lotto in lotti_:
        if lotto.primo_giorno >= giorno:
            break
        trovato = lotto
    return trovato


def _consumo_del_feedback(lotti_: Sequence[Lotto], feedback: Feedback) -> ConsumoOsservato | None:
    """Consumo osservato da un feedback, o `None` se non conta (nessun acquisto prima).

    Un feedback del giorno *d* riguarda la scorta comprata *prima* di *d* (ADR 0029,
    precisazione del 6/12): un «È finito» la mattina e la spesa la sera parlano del lotto
    vecchio. *P* = l'ultimo lotto col primo giorno < *d*, *q* = quantità dei suoi acquisti con
    giorno < *d* (un acquisto dello stesso lotto il giorno *d* o dopo non era ancora in casa),
    *g* = *d* − primo giorno di *P* (sempre ≥ 1): i giorni si contano dal primo giorno del
    lotto come tra due lotti, così sabato + lunedì finiti il sabato dopo valgono
    q / 7, come se il lotto successivo fosse comprato quel giorno. «È finito» → *q*/*g*; «Ne ho
    ancora» → *q*/(*g* + `GIORNI_DI_NE_HO_ANCORA`).
    """
    lotto = _lotto_del_feedback(lotti_, feedback.giorno)
    if lotto is None:
        return None
    giorni = (feedback.giorno - lotto.primo_giorno).days
    if feedback.tipo is TipoFeedback.NE_HO_ANCORA:
        giorni += GIORNI_DI_NE_HO_ANCORA
    return ConsumoOsservato(feedback.giorno, lotto.quantita_prima_del(feedback.giorno) / giorni)


def feedback_contabili(
    acquisti: Sequence[Acquisto], feedback: Iterable[Feedback]
) -> tuple[Feedback, ...]:
    """I feedback con almeno un acquisto in un giorno precedente, nell'ordine dato: gli altri
    (anche quelli del giorno del primo acquisto) non contano né come consumo osservato né per
    il livello."""
    if not acquisti:
        return ()
    primo = acquisti[0].giorno
    return tuple(f for f in feedback if f.giorno > primo)


def consumi_osservati(
    acquisti: Sequence[Acquisto], feedback: Iterable[Feedback] = ()
) -> tuple[ConsumoOsservato, ...]:
    """Consumi osservati in ordine di data (ADR 0029, punto 3).

    Uno per ogni coppia di lotti consecutivi (quantità del primo / giorni tra i primi giorni dei
    due, datato al primo giorno del secondo) e uno per ogni feedback contabile
    (`_consumo_del_feedback`, datato al suo giorno). A parità di giorno i consumi tra lotti
    vengono prima dei feedback (l'ordine non cambia cosa misurano: entrambi riguardano il lotto
    comprato prima di quel giorno); feedback dello stesso giorno restano nell'ordine dato.
    """
    lotti_ = lotti(acquisti)
    datati: list[tuple[date, int, int, ConsumoOsservato]] = []
    for i, (prima, dopo) in enumerate(itertools.pairwise(lotti_)):
        giorni = (dopo.primo_giorno - prima.primo_giorno).days
        datati.append(
            (dopo.primo_giorno, 0, i, ConsumoOsservato(dopo.primo_giorno, prima.quantita / giorni))
        )
    for i, f in enumerate(feedback):
        consumo = _consumo_del_feedback(lotti_, f)
        if consumo is not None:
            datati.append((f.giorno, 1, i, consumo))
    return tuple(c for *_, c in sorted(datati, key=lambda d: d[:3]))


def media_esponenziale(consumi: Sequence[ConsumoOsservato]) -> Decimal | None:
    """Media mobile esponenziale dei consumi, nell'ordine dato: si parte dal primo, poi tasso =
    α × osservato + (1 − α) × tasso (`ALFA_MEDIA_ESPONENZIALE`). `None` senza consumi."""
    if not consumi:
        return None
    tasso = consumi[0].tasso
    for consumo in consumi[1:]:
        tasso = _media(consumo.tasso, tasso)
    return tasso


def _media(osservato: Decimal, tasso: Decimal) -> Decimal:
    return ALFA_MEDIA_ESPONENZIALE * osservato + (1 - ALFA_MEDIA_ESPONENZIALE) * tasso


@dataclass(frozen=True, slots=True)
class Stima:
    """Quanto si scrive in `InventoryItem` per un gruppo; stato e residuo dipendono da «oggi»."""

    livello: int  # 0, 1 o 2 (SPEC §2.2)
    livello_confidenza: LivelloConfidenza
    data_ultimo_acquisto: date
    quantita_ultimo_acquisto: Decimal
    tasso_consumo: Decimal | None  # `unità_base`/giorno; None al livello 0
    # Durata usata al livello 0; None per `non_deperibile` e ai livelli 1 e 2.
    durata_stimata_giorni: int | None
    # Dal feedback più recente sul lotto corrente (giorno > ultimo acquisto); al più uno dei due.
    finito_il: date | None = None  # «È finito»: probabilmente finito da questo giorno
    in_casa_fino_al: date | None = None  # «Ne ho ancora» + 7: in casa e fuori lista fino ad allora
    # Scadenza inserita a mano per l'ultimo acquisto, solo `scadenza_reale` (ADR 0029, punto 4).
    scadenza_reale: date | None = None


def _effetto_sul_lotto_corrente(
    feedback: Sequence[Feedback], data_ultimo_acquisto: date
) -> tuple[date | None, date | None]:
    """(`finito_il`, `in_casa_fino_al`) dal feedback più recente con giorno *dopo* l'ultimo
    acquisto (a parità di giorno, l'ultimo nell'ordine dato): l'altro è `None`. Un feedback del
    giorno dell'ultimo acquisto riguarda la scorta di prima: «È finito» la mattina e la spesa la
    sera non lasciano finito il lotto nuovo."""
    correnti = [f for f in feedback if f.giorno > data_ultimo_acquisto]
    if not correnti:
        return None, None
    ultimo = max(enumerate(correnti), key=lambda c: (c[1].giorno, c[0]))[1]
    if ultimo.tipo is TipoFeedback.FINITO:
        return ultimo.giorno, None
    return None, ultimo.giorno + timedelta(days=GIORNI_DI_NE_HO_ANCORA)


def stima_del_gruppo(
    gruppo: GruppoDaStimare,
    acquisti: Sequence[Acquisto],
    feedback: Sequence[Feedback] = (),
    *,
    scadenza_reale: date | None = None,
) -> Stima | None:
    """Stima da acquisti di `acquisti_per_giorno` (giorni distinti, in ordine) e feedback.

    Contano solo i feedback con un acquisto in un giorno precedente (`feedback_contabili`).
    Livelli:

    - **2** (`alta`): ≥ `ACQUISTI_PER_IL_LIVELLO_2` acquisti con almeno
      `GIORNI_MINIMI_PER_IL_TASSO` giorni tra il primo e l'ultimo, oppure ≥
      `FEEDBACK_PER_IL_LIVELLO_2` feedback; tasso = `media_esponenziale` di tutti i
      `consumi_osservati` (lotti e feedback).
    - **1** (`media`): 2–3 acquisti in almeno 7 giorni, tasso di ADR 0022 (quantità di tutti
      gli acquisti tranne l'ultimo / giorni tra il primo e l'ultimo); oppure 1 feedback. Con
      quel tasso e 1 feedback: α × osservato + (1 − α) × tasso; senza (acquisti in meno di 7
      giorni): tasso = osservato dal feedback. Gli acquisti ravvicinati non danno un tasso
      nemmeno qui (ADR 0022, punto 8).
    - **0** (`bassa`): il resto, con la durata di `durata_livello_0`.

    Acquisti con meno di 7 giorni tra il primo e l'ultimo valgono come uno solo a ogni livello:
    quantità = somma di tutti; altrimenti quella dell'ultimo acquisto. La data è sempre quella
    dell'ultimo acquisto.

    `scadenza_reale` vale solo per i gruppi `scadenza_reale` e se non precede l'ultimo
    acquisto (altrimenti è di una confezione vecchia e si ignora); al livello 0 la durata
    diventa (scadenza − ultimo acquisto) + 1 giorni. `finito_il` e `in_casa_fino_al` vengono da
    `_effetto_sul_lotto_corrente`. Nessun acquisto → `None`: il gruppo non ha `InventoryItem`.
    """
    if not acquisti:
        return None
    primo, ultimo = acquisti[0], acquisti[-1]
    contabili = feedback_contabili(acquisti, feedback)
    finito_il, in_casa_fino_al = _effetto_sul_lotto_corrente(contabili, ultimo.giorno)
    if gruppo.tipo_durata is not TipoDurata.SCADENZA_REALE or (
        scadenza_reale is not None and scadenza_reale < ultimo.giorno
    ):
        scadenza_reale = None
    giorni = (ultimo.giorno - primo.giorno).days
    con_tasso_dagli_acquisti = giorni >= GIORNI_MINIMI_PER_IL_TASSO
    if con_tasso_dagli_acquisti:
        quantita = ultimo.quantita
        consumato = sum((a.quantita for a in acquisti[:-1]), Decimal(0))
        tasso_dagli_acquisti: Decimal | None = consumato / giorni
    else:
        quantita = sum((a.quantita for a in acquisti), Decimal(0))
        tasso_dagli_acquisti = None

    livello, confidenza, tasso = 0, LivelloConfidenza.BASSA, None
    if (len(acquisti) >= ACQUISTI_PER_IL_LIVELLO_2 and con_tasso_dagli_acquisti) or len(
        contabili
    ) >= FEEDBACK_PER_IL_LIVELLO_2:
        tasso = media_esponenziale(consumi_osservati(acquisti, contabili))
        livello, confidenza = 2, LivelloConfidenza.ALTA
    if tasso is None:
        # Livello 1 (o ricaduta dal 2 senza consumi osservati, che le regole non producono).
        tasso = tasso_dagli_acquisti
        if contabili:
            osservato = _consumo_del_feedback(lotti(acquisti), contabili[0])
            assert osservato is not None  # contabile: c'è un acquisto prima
            tasso = osservato.tasso if tasso is None else _media(osservato.tasso, tasso)
        if tasso is not None:
            livello, confidenza = 1, LivelloConfidenza.MEDIA
    durata = None
    if tasso is None:
        durata = durata_livello_0(gruppo)
        if scadenza_reale is not None:
            durata = (scadenza_reale - ultimo.giorno).days + 1
    return Stima(
        livello=livello,
        livello_confidenza=confidenza,
        data_ultimo_acquisto=ultimo.giorno,
        quantita_ultimo_acquisto=quantita,
        tasso_consumo=tasso,
        durata_stimata_giorni=durata,
        finito_il=finito_il,
        in_casa_fino_al=in_casa_fino_al,
        scadenza_reale=scadenza_reale,
    )


class StatoScorta(StrEnum):
    """Stato di un gruppo alla lettura (ADR 0022, punto 6: non si salva in S2)."""

    IN_CASA = "in_casa"
    PROBABILMENTE_FINITO = "probabilmente_finito"
    NON_STIMABILE = "non_stimabile"  # «consumo non ancora stimabile»


@dataclass(frozen=True, slots=True)
class Scorta:
    """Scorta stimata di un gruppo in un giorno (GLOSSARY, «Scorta stimata»)."""

    stato: StatoScorta
    residuo: Decimal | None  # solo al livello 1, in `unità_base`
    fine_stimata: date | None  # primo giorno «probabilmente finito»; None se non stimabile


def _giorni_dall_acquisto(stima: Stima, oggi: date) -> int:
    """Giorni dall'ultimo acquisto a oggi; 0 se lo scontrino ha una data futura (letta male)."""
    return max(0, (oggi - stima.data_ultimo_acquisto).days)


def _giorni_alla_fine(quantita: Decimal, tasso: Decimal) -> int:
    """Il primo giorno dall'acquisto in cui quantità − tasso × giorni, al centesimo
    (`_senza_errore`), è ≤ 0. Si parte da un giorno che non lo supera (⌊(quantità − mezzo
    centesimo) / tasso⌋) e si sale: al più due passi, e lo stesso confronto di `scorta`."""
    meta = TOLLERANZA_DEL_TASSO / 2
    giorni = max(0, int(((quantita - meta) / tasso).to_integral_value(ROUND_FLOOR)))
    while _senza_errore(quantita - tasso * giorni) > 0:
        giorni += 1
    return giorni


def _fine_base(stima: Stima, tipo_durata: TipoDurata) -> date | None:
    """Primo giorno «probabilmente finito» dalla sola stima: dal tasso ai livelli 1 e 2, dalla
    durata al livello 0; `None` per `non_deperibile` al livello 0."""
    if stima.tasso_consumo is not None:
        giorni = _giorni_alla_fine(stima.quantita_ultimo_acquisto, stima.tasso_consumo)
        return stima.data_ultimo_acquisto + timedelta(days=giorni)
    durata = None if tipo_durata is TipoDurata.NON_DEPERIBILE else stima.durata_stimata_giorni
    if durata is None:
        return None
    return stima.data_ultimo_acquisto + timedelta(days=durata)


def _fine_stimata(stima: Stima, tipo_durata: TipoDurata) -> date | None:
    """Primo giorno «probabilmente finito», coi feedback e la scadenza (ADR 0029).

    Si parte da `_fine_base`; «Ne ho ancora» la sposta almeno a `in_casa_fino_al`; «È finito»
    la anticipa al più a `finito_il`; la scadenza (solo `scadenza_reale`) al più al giorno
    dopo. La scadenza si applica per ultima: una confezione scaduta è finita anche se una
    settimana prima l'utente ne aveva ancora (resta comunque fuori lista: `da_comprare`).
    """
    fine = _fine_base(stima, tipo_durata)
    if stima.in_casa_fino_al is not None and fine is not None:
        fine = max(fine, stima.in_casa_fino_al)
    limiti = [stima.finito_il] if stima.finito_il is not None else []
    if tipo_durata is TipoDurata.SCADENZA_REALE and stima.scadenza_reale is not None:
        limiti.append(stima.scadenza_reale + timedelta(days=1))
    if limiti:
        fine = min([*limiti, fine] if fine is not None else limiti)
    return fine


def scorta(stima: Stima, tipo_durata: TipoDurata, *, oggi: date) -> Scorta:
    """Stato, residuo e data di fine di un gruppo il giorno `oggi` (passato da chi chiama).

    Fine: `_fine_stimata` (tasso o durata, poi feedback sul lotto corrente e scadenza).
    «Probabilmente finito» da quel giorno compreso. Livelli 1 e 2, qualunque `tipo_durata`:
    residuo = ultimo acquisto − tasso × giorni passati, finito dal primo giorno col residuo al
    centesimo ≤ 0 (`TOLLERANZA_DEL_TASSO`), e da finito il residuo è 0. Un residuo «in casa» è
    almeno mezzo centesimo: mai un 1E-28 da mostrare; se il gruppo è in casa solo per «Ne ho
    ancora» (il tasso lo darebbe finito) il residuo è `None`: c'è, ma non si sa quanto.
    Livello 0: «in casa» fino alla fine esclusa, nessun residuo; `non_deperibile` è «consumo non
    ancora stimabile» finché un «È finito» non dà una fine.
    """
    fine = _fine_stimata(stima, tipo_durata)
    if fine is None:
        return Scorta(StatoScorta.NON_STIMABILE, None, None)
    tasso = stima.tasso_consumo
    if oggi >= fine:
        # Stato e residuo dalla stessa data: dopo la fine il residuo è 0.
        return Scorta(StatoScorta.PROBABILMENTE_FINITO, None if tasso is None else Decimal(0), fine)
    if tasso is None:
        return Scorta(StatoScorta.IN_CASA, None, fine)
    residuo = stima.quantita_ultimo_acquisto - tasso * _giorni_dall_acquisto(stima, oggi)
    if _senza_errore(residuo) <= 0:
        return Scorta(StatoScorta.IN_CASA, None, fine)
    return Scorta(StatoScorta.IN_CASA, residuo, fine)


def da_comprare(stima: Stima, tipo_durata: TipoDurata, *, oggi: date) -> Decimal | None:
    """Quantità in lista in `unità_base`, non arrotondata; `None` se il gruppo non entra.

    Dopo «Ne ho ancora» il gruppo resta fuori fino a `in_casa_fino_al` escluso. Livelli 1 e 2,
    qualunque `tipo_durata`: entra se residuo − tasso × orizzonte, al centesimo
    (`TOLLERANZA_DEL_TASSO`), è ≤ 0, o se è già finito (anche per «È finito» o per la
    scadenza: residuo 0); quantità = tasso × fabbisogno − residuo. Livello 0
    `durata_stimata`: entra se la fine ≤ oggi + orizzonte; quantità = ultimo acquisto ×
    fabbisogno / durata.
    `scadenza_reale`: stessa condizione, quantità = ultimo acquisto (14/3 di carne fresca non ha
    senso). `non_deperibile` al livello 0: mai. A tutti i livelli, nei primi giorni dall'ultimo
    acquisto (`GIORNI_DI_ATTESA_DOPO_L_ACQUISTO`) entra solo ciò che è già «probabilmente
    finito», anche per un «È finito».
    """
    if stima.in_casa_fino_al is not None and oggi < stima.in_casa_fino_al:
        return None
    adesso = scorta(stima, tipo_durata, oggi=oggi)
    if (
        _giorni_dall_acquisto(stima, oggi) < GIORNI_DI_ATTESA_DOPO_L_ACQUISTO
        and adesso.stato is not StatoScorta.PROBABILMENTE_FINITO
    ):
        return None
    orizzonte = oggi + timedelta(days=ORIZZONTE_LISTA_GIORNI)
    if stima.tasso_consumo is not None:
        tasso = stima.tasso_consumo
        # Residuo `None` = in casa per «Ne ho ancora»: qui non si arriva (uscita sopra).
        residuo = adesso.residuo if adesso.residuo is not None else Decimal(0)
        if _senza_errore(residuo - tasso * ORIZZONTE_LISTA_GIORNI) > 0:
            return None
        return tasso * FABBISOGNO_GIORNI - residuo
    durata = stima.durata_stimata_giorni
    if adesso.fine_stimata is None or durata is None:
        return None
    if adesso.fine_stimata > orizzonte:
        return None
    if tipo_durata is TipoDurata.SCADENZA_REALE:
        return stima.quantita_ultimo_acquisto
    return stima.quantita_ultimo_acquisto * FABBISOGNO_GIORNI / durata


def sarebbe_il_secondo(feedback: Sequence[Feedback], data_ultimo_acquisto: date | None) -> bool:
    """Vero se un nuovo «Ne ho ancora» sarebbe il secondo di seguito, e quindi apre il dialogo
    «Non ti serve o non lo vuoi più?» (ADR 0029, punto 5).

    Cioè: l'ultimo feedback esistente (il giorno più recente; a parità, l'ultimo nell'ordine
    dato) è un «Ne ho ancora» con giorno dopo l'ultimo acquisto, senza acquisti in mezzo. Un
    acquisto lo stesso giorno di quel feedback viene dopo (il feedback riguarda la scorta di
    prima), quindi lo interrompe. Senza acquisti (`None`) basta che l'ultimo sia un «Ne ho
    ancora».
    """
    if not feedback:
        return False
    ultimo = max(enumerate(feedback), key=lambda c: (c[1].giorno, c[0]))[1]
    if ultimo.tipo is not TipoFeedback.NE_HO_ANCORA:
        return False
    return data_ultimo_acquisto is None or ultimo.giorno > data_ultimo_acquisto


def fuori_dalla_lista(
    non_lo_compro_piu_dal: date | None, data_ultimo_acquisto: date | None
) -> bool:
    """Vero se il gruppo è «non lo compro più» e da allora non è stato ricomprato (ADR 0029,
    punto 5): fuori dalla lista, anche dalla scorta extra. Un acquisto lo stesso giorno della
    scelta non lo fa tornare; uno il giorno dopo sì."""
    if non_lo_compro_piu_dal is None:
        return False
    return data_ultimo_acquisto is None or data_ultimo_acquisto <= non_lo_compro_piu_dal


def arrotonda_quantita(quantita: Decimal, unita_base: UnitaBase) -> Decimal:
    """Quantità da mostrare, in lista e nel magazzino (decisione 5 del 3/12).

    kg e L al decimale più vicino, metà per eccesso; `pezzo` per eccesso all'intero. Prima si
    toglie l'errore di rappresentazione: i pezzi al centesimo (`TOLLERANZA_DEL_TASSO`: 2,0006
    pezzi sono 2), kg e L alla scala della quantità salvata (0,001). Una quantità positiva non
    diventa mai 0 (minimo 0,1 o 1 pezzo): la quantità in lista è sempre positiva, e un residuo
    «in casa» non si mostra come 0. Solo un residuo 0 resta 0: «probabilmente finito».
    """
    if unita_base is UnitaBase.PEZZO:
        minimo, arrotondata = _UN_PEZZO, _senza_errore(quantita).quantize(_UN_PEZZO, ROUND_CEILING)
    else:
        minimo = _UN_DECIMALE
        arrotondata = quantita.quantize(_SCALA_DELLA_QUANTITA, ROUND_HALF_UP).quantize(
            _UN_DECIMALE, ROUND_HALF_UP
        )
    if quantita > 0 and arrotondata == 0:
        return minimo
    return arrotondata


def stima_provvisoria(livello: int, numero_acquisti: int, numero_feedback: int = 0) -> bool:
    """Vero se la stima va etichettata «stima provvisoria»: sempre al livello 0 (anche con 3
    acquisti in una settimana, che restano al livello 0), al livello 1 sotto i 3 acquisti e
    senza feedback contabili, mai al livello 2 (ADR 0029).

    Acquisti e feedback non sono in `Stima` né in `InventoryItem`: li conta la lettura del
    database (per i feedback, quelli con un acquisto in un giorno precedente:
    `feedback_contabili`).
    """
    if livello >= 2:
        return False
    if livello == 1:
        return numero_feedback == 0 and numero_acquisti < ACQUISTI_PER_STIMA_DEL_CONSUMO
    return True
