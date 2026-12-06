"""Magazzino: quantità in `unità_base`, acquisti, livello e stima del gruppo (spec
magazzino-lista, ticket 01; ADR 0022, punti 1–3).

Funzioni pure: niente orologio, niente database. Stato, residuo e lista sono del ticket 02.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core.enumerazioni import (
    LivelloConfidenza,
    TipoDurata,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.magazzino import (
    GIORNI_MINIMI_PER_IL_TASSO,
    Acquisto,
    GruppoDaStimare,
    RigaAcquistata,
    Stima,
    acquisti_per_giorno,
    durata_livello_0,
    quantita_in_unita_base,
    stima_del_gruppo,
)

KG, L, PEZZO = UnitaBase.KG, UnitaBase.L, UnitaBase.PEZZO
A_PEZZO, A_PESO = UnitaDiVendita.PEZZO, UnitaDiVendita.PESO_VARIABILE
STIMATA, REALE = TipoDurata.DURATA_STIMATA, TipoDurata.SCADENZA_REALE
NON_DEPERIBILE = TipoDurata.NON_DEPERIBILE


@pytest.mark.parametrize(
    ("riga", "attesa"),
    [
        pytest.param(
            RigaAcquistata(Decimal("0.834"), A_PESO, None, KG, KG), Decimal("0.834"), id="peso"
        ),
        pytest.param(
            RigaAcquistata(Decimal(2), A_PEZZO, Decimal("1.5"), L, L),
            Decimal(3),
            id="confezione: 2 × 1,5 L",
        ),
        pytest.param(
            RigaAcquistata(Decimal(3), A_PEZZO, None, None, PEZZO),
            Decimal(3),
            id="senza formato in gruppo a pezzi",
        ),
        pytest.param(
            RigaAcquistata(Decimal(1), A_PEZZO, None, None, KG), None, id="senza formato, gruppo kg"
        ),
        pytest.param(
            RigaAcquistata(Decimal(1), A_PEZZO, None, L, L), None, id="senza dimensione, gruppo L"
        ),
        pytest.param(
            RigaAcquistata(Decimal(2), A_PEZZO, Decimal("0.5"), KG, L),
            None,
            id="unità del prodotto diversa dal gruppo",
        ),
        pytest.param(
            RigaAcquistata(Decimal("0.6"), A_PESO, None, KG, PEZZO),
            None,
            id="peso variabile in gruppo a pezzi",
        ),
        pytest.param(RigaAcquistata(Decimal(0), A_PEZZO, None, None, PEZZO), None, id="zero"),
        pytest.param(
            RigaAcquistata(Decimal(-1), A_PEZZO, Decimal(1), L, L), None, id="negativa (storno)"
        ),
        pytest.param(RigaAcquistata(Decimal(0), A_PESO, None, KG, KG), None, id="zero kg"),
    ],
)
def test_quantita_di_una_riga_in_unita_base(riga: RigaAcquistata, attesa: Decimal | None) -> None:
    assert quantita_in_unita_base(riga) == attesa


def test_righe_dello_stesso_giorno_sono_un_solo_acquisto_con_la_somma() -> None:
    # Due scontrini del 3/11 (es. Lidl la mattina, Coop la sera): un acquisto solo.
    righe = [(date(2026, 11, 3), Decimal(1)), (date(2026, 11, 3), Decimal("0.5"))]

    assert acquisti_per_giorno(righe) == (Acquisto(date(2026, 11, 3), Decimal("1.5")),)


def test_gli_acquisti_sono_in_ordine_di_giorno_anche_se_le_righe_non_lo_sono() -> None:
    righe = [
        (date(2026, 11, 15), Decimal(2)),
        (date(2026, 11, 1), Decimal(1)),
        (date(2026, 11, 8), Decimal(1)),
        (date(2026, 11, 1), Decimal(1)),
    ]

    assert acquisti_per_giorno(righe) == (
        Acquisto(date(2026, 11, 1), Decimal(2)),
        Acquisto(date(2026, 11, 8), Decimal(1)),
        Acquisto(date(2026, 11, 15), Decimal(2)),
    )


def test_senza_righe_nessun_acquisto() -> None:
    assert acquisti_per_giorno([]) == ()


@pytest.mark.parametrize(
    ("gruppo", "attesa"),
    [
        pytest.param(GruppoDaStimare(STIMATA, 12, "latte e panna"), 12, id="durata del gruppo"),
        pytest.param(GruppoDaStimare(STIMATA, None, "latte e panna"), 7, id="della categoria"),
        pytest.param(GruppoDaStimare(STIMATA, None, None), 30, id="senza durata né categoria"),
        pytest.param(GruppoDaStimare(STIMATA, None, "spezie"), 30, id="categoria fuori lista"),
        # Decisione 3 del 3/12: categoria nella lista ma senza durata tipica → ripiego.
        pytest.param(
            GruppoDaStimare(STIMATA, None, "pasta, riso e cereali"),
            30,
            id="categoria senza durata",
        ),
        pytest.param(GruppoDaStimare(REALE, None, "carne fresca"), 3, id="scadenza reale"),
        pytest.param(GruppoDaStimare(REALE, 5, "altro"), 3, id="scadenza reale, durata ignorata"),
        pytest.param(GruppoDaStimare(NON_DEPERIBILE, None, "surgelati"), None, id="non deperibile"),
        pytest.param(
            GruppoDaStimare(NON_DEPERIBILE, 60, None), None, id="non deperibile con durata"
        ),
    ],
)
def test_durata_al_livello_0(gruppo: GruppoDaStimare, attesa: int | None) -> None:
    assert durata_livello_0(gruppo) == attesa


LATTE = GruppoDaStimare(STIMATA, None, "latte e panna")


def test_senza_acquisti_nessuna_stima() -> None:
    assert stima_del_gruppo(LATTE, ()) is None


@pytest.mark.parametrize(
    ("gruppo", "durata"),
    [
        pytest.param(LATTE, 7, id="durata stimata"),
        pytest.param(GruppoDaStimare(STIMATA, 12, "latte e panna"), 12, id="durata del gruppo"),
        pytest.param(GruppoDaStimare(STIMATA, None, None), 30, id="senza durata né categoria"),
        pytest.param(GruppoDaStimare(STIMATA, None, "spezie"), 30, id="categoria fuori lista"),
        pytest.param(GruppoDaStimare(REALE, None, "carne fresca"), 3, id="scadenza reale"),
        pytest.param(GruppoDaStimare(NON_DEPERIBILE, None, "surgelati"), None, id="non deperibile"),
    ],
)
def test_un_acquisto_da_livello_0_con_confidenza_bassa(
    gruppo: GruppoDaStimare, durata: int | None
) -> None:
    acquisti = (Acquisto(date(2026, 11, 3), Decimal("1.5")),)

    assert stima_del_gruppo(gruppo, acquisti) == Stima(
        livello=0,
        livello_confidenza=LivelloConfidenza.BASSA,
        data_ultimo_acquisto=date(2026, 11, 3),
        quantita_ultimo_acquisto=Decimal("1.5"),
        tasso_consumo=None,
        durata_stimata_giorni=durata,
    )


def test_tre_acquisti_danno_livello_1_col_tasso_della_formula() -> None:
    # Tutti gli acquisti tranne l'ultimo (1 + 1 L) / giorni tra primo e ultimo (14) = 2/14 L/giorno.
    acquisti = (
        Acquisto(date(2026, 11, 1), Decimal(1)),
        Acquisto(date(2026, 11, 8), Decimal(1)),
        Acquisto(date(2026, 11, 15), Decimal(2)),
    )

    assert stima_del_gruppo(LATTE, acquisti) == Stima(
        livello=1,
        livello_confidenza=LivelloConfidenza.MEDIA,
        data_ultimo_acquisto=date(2026, 11, 15),
        quantita_ultimo_acquisto=Decimal(2),
        tasso_consumo=Decimal(2) / Decimal(14),
        durata_stimata_giorni=None,
    )


def test_quattro_acquisti_in_almeno_7_giorni_passano_al_livello_2() -> None:
    # Fino a ADR 0029 restavano al livello 1 (tasso 6/20). Lotti: 1/11, 6/11, 11/11, 21/11 (a 5
    # e 10 giorni l'uno dall'altro). Consumi osservati 1/5, 2/5, 3/10; media esponenziale:
    # 0,2 → 0,3 × 0,4 + 0,7 × 0,2 = 0,26 → 0,3 × 0,3 + 0,7 × 0,26 = 0,272.
    acquisti = (
        Acquisto(date(2026, 11, 1), Decimal(1)),
        Acquisto(date(2026, 11, 6), Decimal(2)),
        Acquisto(date(2026, 11, 11), Decimal(3)),
        Acquisto(date(2026, 11, 21), Decimal(1)),
    )

    stima = stima_del_gruppo(LATTE, acquisti)

    assert stima is not None
    assert (stima.livello, stima.livello_confidenza) == (2, LivelloConfidenza.ALTA)
    assert stima.tasso_consumo == Decimal("0.272")


def test_un_non_deperibile_con_due_acquisti_ha_il_tasso() -> None:
    pasta = GruppoDaStimare(NON_DEPERIBILE, None, "pasta, riso e cereali")
    acquisti = (Acquisto(date(2026, 10, 1), Decimal(2)), Acquisto(date(2026, 10, 21), Decimal(1)))

    stima = stima_del_gruppo(pasta, acquisti)

    assert stima is not None
    assert stima.livello == 1
    assert stima.tasso_consumo == Decimal("0.1")
    assert stima.durata_stimata_giorni is None


def test_acquisti_tutti_lo_stesso_giorno_restano_al_livello_0() -> None:
    righe = [(date(2026, 11, 3), Decimal(1)), (date(2026, 11, 3), Decimal(1))]

    stima = stima_del_gruppo(LATTE, acquisti_per_giorno(righe))

    assert stima is not None
    assert (stima.livello, stima.quantita_ultimo_acquisto) == (0, Decimal(2))
    assert stima.tasso_consumo is None


# Revisione, difetto 5 (decisione di Youness): il livello 1 vuole almeno 2 acquisti e almeno
# `GIORNI_MINIMI_PER_IL_TASSO` giorni tra il primo e l'ultimo; sotto, livello 0 con la somma.
ACQUA = GruppoDaStimare(NON_DEPERIBILE, None, "acqua e bibite")
YOGURT = GruppoDaStimare(STIMATA, 10, "yogurt e dessert")


def test_acquisti_ravvicinati_sono_un_acquisto_solo_al_livello_0_con_la_somma() -> None:
    # 9 L sabato 21/11 e 9 L domenica 22/11: non 9 L al giorno.
    acquisti = (Acquisto(date(2026, 11, 21), Decimal(9)), Acquisto(date(2026, 11, 22), Decimal(9)))

    assert stima_del_gruppo(ACQUA, acquisti) == Stima(
        livello=0,
        livello_confidenza=LivelloConfidenza.BASSA,
        data_ultimo_acquisto=date(2026, 11, 22),
        quantita_ultimo_acquisto=Decimal(18),
        tasso_consumo=None,
        durata_stimata_giorni=None,
    )


def test_tre_acquisti_in_cinque_giorni_restano_al_livello_0_con_la_durata() -> None:
    acquisti = (
        Acquisto(date(2026, 11, 16), Decimal(4)),
        Acquisto(date(2026, 11, 18), Decimal(4)),
        Acquisto(date(2026, 11, 21), Decimal(2)),
    )

    assert stima_del_gruppo(YOGURT, acquisti) == Stima(
        livello=0,
        livello_confidenza=LivelloConfidenza.BASSA,
        data_ultimo_acquisto=date(2026, 11, 21),
        quantita_ultimo_acquisto=Decimal(10),
        tasso_consumo=None,
        durata_stimata_giorni=10,
    )


@pytest.mark.parametrize(
    ("giorni", "livello"),
    [
        pytest.param(GIORNI_MINIMI_PER_IL_TASSO - 1, 0, id="6 giorni: livello 0"),
        pytest.param(GIORNI_MINIMI_PER_IL_TASSO, 1, id="esattamente 7 giorni: livello 1"),
    ],
)
def test_il_livello_1_vuole_almeno_7_giorni_tra_primo_e_ultimo_acquisto(
    giorni: int, livello: int
) -> None:
    primo = date(2026, 11, 1)
    acquisti = (
        Acquisto(primo, Decimal(1)),
        Acquisto(primo + timedelta(days=giorni), Decimal(1)),
    )

    stima = stima_del_gruppo(LATTE, acquisti)

    assert stima is not None
    assert stima.livello == livello
    assert (stima.tasso_consumo is None) is (livello == 0)
    assert GIORNI_MINIMI_PER_IL_TASSO == 7
