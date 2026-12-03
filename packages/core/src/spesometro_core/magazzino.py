"""Magazzino ai livelli 0–1 come funzioni pure (SPEC §2.2; ADR 0005, 0009, 0022).

Dalle righe abbinate di un `ProductGroup` si ricavano gli acquisti (un giorno = un acquisto,
quantità sommate in `unità_base`) e dagli acquisti la stima scritta in `InventoryItem`. Nessuna
query e nessun orologio: le righe le legge il pacchetto del database.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.enumerazioni import (
    LivelloConfidenza,
    TipoDurata,
    UnitaBase,
    UnitaDiVendita,
)

# `scadenza_reale` senza data inserita a mano (in S2 non si inserisce): ADR 0022, punto 2.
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
class Stima:
    """Quanto si scrive in `InventoryItem` per un gruppo; stato e residuo dipendono da «oggi»."""

    livello: int  # 0 o 1 in S2
    livello_confidenza: LivelloConfidenza
    data_ultimo_acquisto: date
    quantita_ultimo_acquisto: Decimal
    tasso_consumo: Decimal | None  # `unità_base`/giorno; None al livello 0
    # Durata usata al livello 0; None per `non_deperibile` e al livello 1.
    durata_stimata_giorni: int | None


def stima_del_gruppo(gruppo: GruppoDaStimare, acquisti: Sequence[Acquisto]) -> Stima | None:
    """Stima dagli acquisti di `acquisti_per_giorno` (giorni distinti, in ordine).

    1 acquisto, o acquisti con meno di `GIORNI_MINIMI_PER_IL_TASSO` giorni tra il primo e
    l'ultimo → livello 0, `bassa`, con la durata della regola del livello 0, il giorno
    dell'ultimo acquisto e la somma delle quantità di tutti gli acquisti, come se fossero uno
    solo. 2 o più acquisti in almeno 7 giorni → livello 1, `media`, per qualunque `tipo_durata`:
    tasso = quantità di tutti gli acquisti tranne l'ultimo / giorni tra il primo e l'ultimo. Il
    livello 2 non esiste in S2 (ADR 0022, punto 3). Nessun acquisto → `None`: il gruppo non ha
    `InventoryItem`.
    """
    if not acquisti:
        return None
    primo, ultimo = acquisti[0], acquisti[-1]
    if (ultimo.giorno - primo.giorno).days < GIORNI_MINIMI_PER_IL_TASSO:
        return Stima(
            livello=0,
            livello_confidenza=LivelloConfidenza.BASSA,
            data_ultimo_acquisto=ultimo.giorno,
            quantita_ultimo_acquisto=sum((a.quantita for a in acquisti), Decimal(0)),
            tasso_consumo=None,
            durata_stimata_giorni=durata_livello_0(gruppo),
        )
    consumato = sum((a.quantita for a in acquisti[:-1]), Decimal(0))
    return Stima(
        livello=1,
        livello_confidenza=LivelloConfidenza.MEDIA,
        data_ultimo_acquisto=ultimo.giorno,
        quantita_ultimo_acquisto=ultimo.quantita,
        tasso_consumo=consumato / (ultimo.giorno - primo.giorno).days,
        durata_stimata_giorni=None,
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


def scorta(stima: Stima, tipo_durata: TipoDurata, *, oggi: date) -> Scorta:
    """Stato, residuo e data di fine di un gruppo il giorno `oggi` (passato da chi chiama).

    Livello 1, qualunque `tipo_durata`: residuo = ultimo acquisto − tasso × giorni passati;
    finito dal primo giorno col residuo al centesimo ≤ 0 (`TOLLERANZA_DEL_TASSO`), e allora il
    residuo è 0. Un residuo «in casa» è almeno mezzo centesimo: mai un 1E-28 da mostrare.
    Livello 0: «in casa» fino a ultimo acquisto + durata escluso, nessun residuo;
    `non_deperibile` è «consumo non ancora stimabile» per sempre.
    """
    if stima.tasso_consumo is not None:
        tasso = stima.tasso_consumo
        giorni_alla_fine = _giorni_alla_fine(stima.quantita_ultimo_acquisto, tasso)
        fine = stima.data_ultimo_acquisto + timedelta(days=giorni_alla_fine)
        if oggi >= fine:
            # Stato e residuo dalla stessa data: dopo la fine il residuo è 0.
            return Scorta(StatoScorta.PROBABILMENTE_FINITO, Decimal(0), fine)
        giorni = _giorni_dall_acquisto(stima, oggi)
        return Scorta(StatoScorta.IN_CASA, stima.quantita_ultimo_acquisto - tasso * giorni, fine)
    durata = None if tipo_durata is TipoDurata.NON_DEPERIBILE else stima.durata_stimata_giorni
    if durata is None:
        return Scorta(StatoScorta.NON_STIMABILE, None, None)
    fine = stima.data_ultimo_acquisto + timedelta(days=durata)
    stato = StatoScorta.PROBABILMENTE_FINITO if oggi >= fine else StatoScorta.IN_CASA
    return Scorta(stato, None, fine)


def da_comprare(stima: Stima, tipo_durata: TipoDurata, *, oggi: date) -> Decimal | None:
    """Quantità in lista in `unità_base`, non arrotondata; `None` se il gruppo non entra.

    Livello 1, qualunque `tipo_durata`: entra se residuo − tasso × orizzonte, al centesimo
    (`TOLLERANZA_DEL_TASSO`), è ≤ 0; quantità =
    tasso × fabbisogno − residuo. Livello 0 `durata_stimata`: entra se ultimo acquisto + durata
    ≤ oggi + orizzonte; quantità = ultimo acquisto × fabbisogno / durata. `scadenza_reale`:
    stessa condizione, quantità = ultimo acquisto (14/3 di carne fresca non ha senso).
    `non_deperibile` al livello 0: mai. A tutti i livelli, nei primi giorni dall'ultimo acquisto
    (`GIORNI_DI_ATTESA_DOPO_L_ACQUISTO`) entra solo ciò che è già «probabilmente finito».
    """
    adesso = scorta(stima, tipo_durata, oggi=oggi)
    if (
        _giorni_dall_acquisto(stima, oggi) < GIORNI_DI_ATTESA_DOPO_L_ACQUISTO
        and adesso.stato is not StatoScorta.PROBABILMENTE_FINITO
    ):
        return None
    if stima.tasso_consumo is not None and adesso.residuo is not None:
        tasso, residuo = stima.tasso_consumo, adesso.residuo
        if _senza_errore(residuo - tasso * ORIZZONTE_LISTA_GIORNI) > 0:
            return None
        return tasso * FABBISOGNO_GIORNI - residuo
    durata = stima.durata_stimata_giorni
    if adesso.fine_stimata is None or durata is None:
        return None
    if adesso.fine_stimata > oggi + timedelta(days=ORIZZONTE_LISTA_GIORNI):
        return None
    if tipo_durata is TipoDurata.SCADENZA_REALE:
        return stima.quantita_ultimo_acquisto
    return stima.quantita_ultimo_acquisto * FABBISOGNO_GIORNI / durata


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


def stima_provvisoria(livello: int, numero_acquisti: int) -> bool:
    """Vero se la stima va etichettata «stima provvisoria»: sempre al livello 0 (anche con 3
    acquisti in una settimana, che restano al livello 0), e al livello 1 sotto i 3 acquisti.

    Il numero di acquisti non è in `Stima` né in `InventoryItem`: lo dà la lettura del database.
    """
    return livello == 0 or numero_acquisti < ACQUISTI_PER_STIMA_DEL_CONSUMO
