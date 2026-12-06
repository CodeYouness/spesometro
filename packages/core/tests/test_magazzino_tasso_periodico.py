"""Magazzino: arrotondamenti per eccesso con un tasso che non è un `Decimal` esatto (revisione
di magazzino-lista, difetto 1).

Il tasso del livello 1 è una divisione spesso periodica (1/3, 1/7, 1/9 L al giorno) e
`inventory_item` lo salva a 4 decimali: le pagine ricalcolano scorta e lista dal tasso salvato.
Ogni scenario si prova due volte: con la `Stima` esatta di `stima_del_gruppo` e con la `Stima`
come la ricostruisce la lettura dal database (tasso a 0,0001, quantità a 0,001). Il riferimento
è l'aritmetica esatta di `Fraction`.
"""

import math
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from spesometro_core.enumerazioni import TipoDurata, UnitaBase
from spesometro_core.magazzino import (
    FABBISOGNO_GIORNI,
    GIORNI_DI_ATTESA_DOPO_L_ACQUISTO,
    GIORNI_MINIMI_PER_IL_TASSO,
    ORIZZONTE_LISTA_GIORNI,
    TOLLERANZA_DEL_TASSO,
    Acquisto,
    GruppoDaStimare,
    Scorta,
    StatoScorta,
    Stima,
    arrotonda_quantita,
    da_comprare,
    scorta,
    stima_del_gruppo,
)

STIMATA = TipoDurata.DURATA_STIMATA
IN_CASA, FINITO = StatoScorta.IN_CASA, StatoScorta.PROBABILMENTE_FINITO
L, PEZZO = UnitaBase.L, UnitaBase.PEZZO
GRUPPO = GruppoDaStimare(STIMATA, None, None)
PRIMO = date(2026, 11, 1)


def come_dal_database(stima: Stima) -> Stima:
    """La `Stima` come la ricostruisce `voci_magazzino`: `tasso_consumo` `numeric(10,4)` e
    `quantita_ultimo_acquisto` `numeric(10,3)`, arrotondati come Postgres (metà lontano da 0)."""
    assert stima.tasso_consumo is not None
    return Stima(
        livello=stima.livello,
        livello_confidenza=stima.livello_confidenza,
        data_ultimo_acquisto=stima.data_ultimo_acquisto,
        quantita_ultimo_acquisto=stima.quantita_ultimo_acquisto.quantize(
            Decimal("0.001"), ROUND_HALF_UP
        ),
        tasso_consumo=max(
            stima.tasso_consumo.quantize(Decimal("0.0001"), ROUND_HALF_UP), Decimal("0.0001")
        ),
        durata_stimata_giorni=stima.durata_stimata_giorni,
    )


def acquisti_minimi(intervallo: int) -> int:
    """Quanti acquisti, uno ogni `intervallo` giorni, coprono `GIORNI_MINIMI_PER_IL_TASSO`: il
    livello 1 (difetto 5). Il tasso è lo stesso con più acquisti uguali."""
    return max(2, math.ceil(GIORNI_MINIMI_PER_IL_TASSO / intervallo) + 1)


def ogni(quantita: int, intervallo: int, *, acquisti: int | None = None) -> Stima:
    """`acquisti` acquisti uguali di `quantita`, uno ogni `intervallo` giorni dal 1/11; di
    default quanti bastano per il livello 1. Con 4 o più acquisti il livello è 2 (ADR 0029):
    consumi osservati tutti uguali, quindi lo stesso tasso (anche coi lotti a meno di 3 giorni)."""
    if acquisti is None:
        acquisti = acquisti_minimi(intervallo)
    stima = stima_del_gruppo(
        GRUPPO,
        [
            Acquisto(PRIMO + timedelta(days=intervallo * i), Decimal(quantita))
            for i in range(acquisti)
        ],
    )
    assert stima is not None
    assert stima.livello == (1 if acquisti < 4 else 2)
    return stima


ESATTA_O_SALVATA = pytest.mark.parametrize(
    "dal_database", [False, True], ids=["tasso esatto", "tasso salvato"]
)


def _forse_dal_database(stima: Stima, dal_database: bool) -> Stima:
    return come_dal_database(stima) if dal_database else stima


@ESATTA_O_SALVATA
def test_un_litro_ogni_tre_giorni_e_finito_tre_giorni_dopo_con_residuo_zero(
    dal_database: bool,
) -> None:
    # 1 L il 1/11, il 4/11, il 7/11 e il 10/11 (dal difetto 5 il livello 1 vuole 7 giorni; il
    # caso della revisione era 1/11 e 4/11). Tasso 1/3 L al giorno, salvato 0,3333: il 13/11
    # 1 − 3 × 0,3333 = 0,0001 non è «in casa ≈ 0,1 L».
    stima = _forse_dal_database(ogni(1, 3), dal_database)
    assert stima.data_ultimo_acquisto == date(2026, 11, 10)

    assert scorta(stima, STIMATA, oggi=date(2026, 11, 13)) == Scorta(
        FINITO, Decimal(0), date(2026, 11, 13)
    )
    vigilia = scorta(stima, STIMATA, oggi=date(2026, 11, 12))
    assert vigilia.stato is IN_CASA
    assert vigilia.residuo is not None
    assert arrotonda_quantita(vigilia.residuo, L) == Decimal("0.3")


@ESATTA_O_SALVATA
@pytest.mark.parametrize(
    ("quantita", "intervallo"),
    [
        pytest.param(1, 9, id="1 L ogni 9 giorni"),
        pytest.param(1, 3, id="1 pezzo ogni 3 giorni"),
        pytest.param(2, 7, id="2 pezzi ogni 7 giorni"),
    ],
)
def test_la_fine_e_ultimo_acquisto_piu_intervallo(
    quantita: int, intervallo: int, dal_database: bool
) -> None:
    stima = _forse_dal_database(ogni(quantita, intervallo), dal_database)
    fine = stima.data_ultimo_acquisto + timedelta(days=intervallo)

    assert scorta(stima, STIMATA, oggi=fine).fine_stimata == fine
    assert scorta(stima, STIMATA, oggi=fine - timedelta(days=1)).stato is IN_CASA


@ESATTA_O_SALVATA
def test_un_pezzo_ogni_sette_giorni_mette_in_lista_due_pezzi(dal_database: bool) -> None:
    # Tasso 1/7, salvato 0,1429: 14 × 0,1429 = 2,0006 pezzi non sono 3.
    stima = _forse_dal_database(ogni(1, 7), dal_database)
    finito = stima.data_ultimo_acquisto + timedelta(days=7)

    quantita = da_comprare(stima, STIMATA, oggi=finito)

    assert quantita is not None
    assert arrotonda_quantita(quantita, PEZZO) == 2


@ESATTA_O_SALVATA
def test_entra_in_lista_il_giorno_in_cui_il_residuo_basta_esattamente_sette_giorni(
    dal_database: bool,
) -> None:
    # 1 L ogni 9 giorni: dopo 2 giorni restano 7/9 L, il consumo di 7 giorni. Bordo: dentro.
    stima = _forse_dal_database(ogni(1, 9), dal_database)

    quantita = da_comprare(stima, STIMATA, oggi=stima.data_ultimo_acquisto + timedelta(days=3))

    assert quantita is not None


def _residuo_esatto(quantita: int, intervallo: int, giorni: int) -> Fraction:
    return Fraction(quantita) * max(0, intervallo - giorni) / intervallo


def _in_lista_esatta(quantita: int, intervallo: int, giorni: int) -> Fraction | None:
    """`da_comprare` in aritmetica esatta: tasso q/d, residuo, attesa, orizzonte e fabbisogno."""
    tasso = Fraction(quantita, intervallo)
    residuo = _residuo_esatto(quantita, intervallo, giorni)
    if giorni < GIORNI_DI_ATTESA_DOPO_L_ACQUISTO and residuo > 0:
        return None
    if residuo - tasso * ORIZZONTE_LISTA_GIORNI > 0:
        return None
    return tasso * FABBISOGNO_GIORNI - residuo


def _mezzo_per_eccesso_esatto(valore: Fraction) -> Decimal:
    """Un decimale, metà per eccesso, mai 0 per un valore positivo (`arrotonda_quantita`)."""
    decimi = Decimal(math.floor(valore * 10 + Fraction(1, 2))) / 10
    return max(decimi, Decimal("0.1")) if valore > 0 else Decimal(0)


@ESATTA_O_SALVATA
@pytest.mark.parametrize("quantita", range(1, 13))
def test_a_tappeto_fine_ingresso_e_quantita_come_in_aritmetica_esatta(
    quantita: int, dal_database: bool
) -> None:
    """Acquisti uguali (quanti bastano per il livello 1, e uno in più), quantità 1–12,
    intervalli 1–60 giorni, ogni giorno fino a 20 dopo la
    fine: fine stimata = ultimo acquisto + intervallo; ingresso in lista e quantità come in
    aritmetica esatta (tasso × 14 − residuo); pezzi per eccesso esatti; residuo «in casa» mai
    sotto la mezza tolleranza (niente 1E-28).

    Al decimale (kg e L) il confronto esatto vale per il tasso esatto; col tasso salvato un
    valore esatto a metà del decimale (0,75) può uscire 0,7493 e andare per difetto: lo scarto
    resta sotto la mezza tolleranza, che è quanto si controlla.
    """
    errori = []
    for intervallo in range(1, 61):
        minimi = acquisti_minimi(intervallo)
        for acquisti in (minimi, minimi + 1):
            stima = _forse_dal_database(ogni(quantita, intervallo, acquisti=acquisti), dal_database)
            ultimo = stima.data_ultimo_acquisto
            caso = (quantita, intervallo, acquisti)
            if scorta(stima, STIMATA, oggi=ultimo).fine_stimata != ultimo + timedelta(
                days=intervallo
            ):
                errori.append(("fine", caso))
            for giorni in range(intervallo + 20):
                oggi = ultimo + timedelta(days=giorni)
                adesso = scorta(stima, STIMATA, oggi=oggi)
                residuo = _residuo_esatto(quantita, intervallo, giorni)
                assert adesso.residuo is not None
                if (adesso.stato is FINITO) != (residuo == 0):
                    errori.append(("stato", caso, giorni))
                if adesso.stato is IN_CASA and adesso.residuo < TOLLERANZA_DEL_TASSO / 2:
                    errori.append(("residuo microscopico", caso, giorni, adesso.residuo))
                if abs(Fraction(adesso.residuo) - residuo) >= Fraction(TOLLERANZA_DEL_TASSO) / 2:
                    errori.append(("residuo", caso, giorni, adesso.residuo))
                calcolata = da_comprare(stima, STIMATA, oggi=oggi)
                esatta = _in_lista_esatta(quantita, intervallo, giorni)
                if (calcolata is None) != (esatta is None):
                    errori.append(("ingresso", caso, giorni, calcolata))
                    continue
                if calcolata is None or esatta is None:
                    continue
                if abs(Fraction(calcolata) - esatta) >= Fraction(TOLLERANZA_DEL_TASSO) / 2:
                    errori.append(("quantità", caso, giorni, calcolata))
                if arrotonda_quantita(calcolata, PEZZO) != math.ceil(esatta):
                    errori.append(("pezzi", caso, giorni, calcolata))
                if not dal_database and (
                    arrotonda_quantita(calcolata, L) != _mezzo_per_eccesso_esatto(esatta)
                    or arrotonda_quantita(adesso.residuo, L) != _mezzo_per_eccesso_esatto(residuo)
                ):
                    errori.append(("decimale", caso, giorni, calcolata, adesso.residuo))

    assert errori == []
