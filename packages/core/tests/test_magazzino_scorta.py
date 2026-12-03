"""Magazzino: scorta alla lettura, ingresso in lista e quantità (spec magazzino-lista, ticket
02; ADR 0022, punti 2–4 e 6; decisioni del 3/12: attesa dopo l'acquisto, stima provvisoria,
arrotondamenti).

Funzioni pure: «oggi» è un argomento, niente database.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core.enumerazioni import LivelloConfidenza, TipoDurata, UnitaBase
from spesometro_core.magazzino import (
    DURATA_SCADENZA_REALE_GIORNI,
    Acquisto,
    GruppoDaStimare,
    Scorta,
    StatoScorta,
    Stima,
    arrotonda_quantita,
    da_comprare,
    scorta,
    stima_del_gruppo,
    stima_provvisoria,
)

STIMATA, REALE = TipoDurata.DURATA_STIMATA, TipoDurata.SCADENZA_REALE
NON_DEPERIBILE = TipoDurata.NON_DEPERIBILE
IN_CASA, FINITO = StatoScorta.IN_CASA, StatoScorta.PROBABILMENTE_FINITO
NON_STIMABILE = StatoScorta.NON_STIMABILE
KG, L, PEZZO = UnitaBase.KG, UnitaBase.L, UnitaBase.PEZZO

ACQUISTO = date(2026, 12, 1)


def giorno(n: int) -> date:
    """L'n-esimo giorno dopo l'ultimo acquisto (0 = il giorno stesso)."""
    return ACQUISTO + timedelta(days=n)


def stima_0(quantita: str, durata: int | None) -> Stima:
    return Stima(
        livello=0,
        livello_confidenza=LivelloConfidenza.BASSA,
        data_ultimo_acquisto=ACQUISTO,
        quantita_ultimo_acquisto=Decimal(quantita),
        tasso_consumo=None,
        durata_stimata_giorni=durata,
    )


@pytest.mark.parametrize(
    ("tipo", "durata", "oggi", "attesa"),
    [
        pytest.param(
            STIMATA, 7, giorno(6), Scorta(IN_CASA, None, giorno(7)), id="stimata, vigilia"
        ),
        pytest.param(STIMATA, 7, giorno(7), Scorta(FINITO, None, giorno(7)), id="stimata, fine"),
        pytest.param(
            REALE,
            DURATA_SCADENZA_REALE_GIORNI,
            giorno(2),
            Scorta(IN_CASA, None, giorno(3)),
            id="reale, vigilia",
        ),
        pytest.param(
            REALE,
            DURATA_SCADENZA_REALE_GIORNI,
            giorno(3),
            Scorta(FINITO, None, giorno(3)),
            id="reale, fine",
        ),
        pytest.param(
            NON_DEPERIBILE,
            None,
            giorno(365),
            Scorta(NON_STIMABILE, None, None),
            id="non deperibile, dopo un anno",
        ),
    ],
)
def test_scorta_al_livello_0(
    tipo: TipoDurata, durata: int | None, oggi: date, attesa: Scorta
) -> None:
    assert scorta(stima_0("1", durata), tipo, oggi=oggi) == attesa


def stima_1(quantita: str, tasso: str) -> Stima:
    return Stima(
        livello=1,
        livello_confidenza=LivelloConfidenza.MEDIA,
        data_ultimo_acquisto=ACQUISTO,
        quantita_ultimo_acquisto=Decimal(quantita),
        tasso_consumo=Decimal(tasso),
        durata_stimata_giorni=None,
    )


@pytest.mark.parametrize("tipo", [STIMATA, REALE, NON_DEPERIBILE])
@pytest.mark.parametrize(
    ("oggi", "stato", "residuo"),
    [
        pytest.param(giorno(0), IN_CASA, "1", id="giorno dell'acquisto"),
        pytest.param(giorno(2), IN_CASA, "0.4", id="a metà consumo"),
        pytest.param(giorno(3), IN_CASA, "0.1", id="vigilia"),
        pytest.param(giorno(4), FINITO, "0", id="si azzera"),
        pytest.param(giorno(30), FINITO, "0", id="mai negativo"),
    ],
)
def test_scorta_al_livello_1(
    tipo: TipoDurata, oggi: date, stato: StatoScorta, residuo: str
) -> None:
    # 1 L a 0,3 L/giorno: 1 / 0,3 = 3,33 giorni, quindi finito dal quarto giorno.
    assert scorta(stima_1("1", "0.3"), tipo, oggi=oggi) == Scorta(
        stato, Decimal(residuo), giorno(4)
    )


def test_scorta_col_tasso_periodico_di_stima_del_gruppo_finisce_il_giorno_giusto() -> None:
    # 1 L ogni tre giorni per 9 giorni, l'ultimo oggi: tasso 3/9 L/giorno (divisione esatta,
    # periodica). Almeno 7 giorni tra primo e ultimo acquisto per il livello 1 (difetto 5).
    gruppo = GruppoDaStimare(STIMATA, None, None)
    stima = stima_del_gruppo(gruppo, [Acquisto(giorno(n), Decimal(1)) for n in (-9, -6, -3, 0)])
    assert stima is not None
    vigilia = scorta(stima, STIMATA, oggi=giorno(2))
    fine = scorta(stima, STIMATA, oggi=giorno(3))
    assert (vigilia.stato, fine.stato) == (IN_CASA, FINITO)
    assert vigilia.residuo is not None and vigilia.residuo > 0
    assert (fine.residuo, fine.fine_stimata) == (Decimal(0), giorno(3))


def test_scorta_con_ultimo_acquisto_dopo_oggi_non_supera_l_acquisto() -> None:
    # Data dello scontrino nel futuro (letta male): il residuo resta la quantità comprata.
    assert scorta(stima_1("1", "0.3"), STIMATA, oggi=giorno(-2)).residuo == Decimal(1)


@pytest.mark.parametrize(
    ("quantita", "durata", "oggi", "attesa"),
    [
        pytest.param("1", 14, giorno(6), None, id="finisce fra 8 giorni: fuori"),
        pytest.param("1", 14, giorno(7), "1", id="finisce fra 7 giorni: dentro (bordo)"),
        pytest.param("1", 14, giorno(20), "1", id="già finito"),
        pytest.param("0.5", 28, giorno(21), "0.25", id="riportata a 14 giorni"),
    ],
)
def test_da_comprare_al_livello_0_durata_stimata(
    quantita: str, durata: int, oggi: date, attesa: str | None
) -> None:
    risultato = da_comprare(stima_0(quantita, durata), STIMATA, oggi=oggi)
    assert risultato == (None if attesa is None else Decimal(attesa))


def test_da_comprare_al_livello_0_scadenza_reale_e_quanto_comprato_l_ultima_volta() -> None:
    # Carne fresca: 0,6 kg, finita dopo 3 giorni; non 0,6 × 14 / 3.
    stima = stima_0("0.6", DURATA_SCADENZA_REALE_GIORNI)
    assert da_comprare(stima, REALE, oggi=giorno(3)) == Decimal("0.6")


@pytest.mark.parametrize("oggi", [giorno(0), giorno(30), giorno(365)])
def test_da_comprare_al_livello_0_non_deperibile_mai(oggi: date) -> None:
    assert da_comprare(stima_0("1", None), NON_DEPERIBILE, oggi=oggi) is None


@pytest.mark.parametrize("tipo", [STIMATA, REALE, NON_DEPERIBILE])
@pytest.mark.parametrize(
    ("oggi", "attesa"),
    [
        # 2,5 L a 0,25 L/giorno: fabbisogno per 7 giorni 1,75 L, per 14 giorni 3,5 L.
        pytest.param(giorno(2), None, id="residuo 2 L copre più di 7 giorni: fuori"),
        pytest.param(giorno(3), "1.75", id="residuo 1,75 L = 7 giorni: dentro (bordo)"),
        pytest.param(giorno(6), "2.5", id="residuo 1 L"),
        pytest.param(giorno(10), "3.5", id="già finito"),
    ],
)
def test_da_comprare_al_livello_1(tipo: TipoDurata, oggi: date, attesa: str | None) -> None:
    risultato = da_comprare(stima_1("2.5", "0.25"), tipo, oggi=oggi)
    assert risultato == (None if attesa is None else Decimal(attesa))


@pytest.mark.parametrize(
    ("stima", "oggi", "attesa"),
    [
        # Decisione del 3/12: nei giorni 0, 1, 2 dopo l'acquisto non entra, salvo se già finito.
        pytest.param(stima_0("1", 7), giorno(0), None, id="latte, giorno dell'acquisto"),
        pytest.param(stima_0("1", 7), giorno(2), None, id="latte, secondo giorno dopo"),
        pytest.param(stima_0("1", 7), giorno(3), "2", id="latte 1 L, durata 7: 2 L dal terzo"),
        pytest.param(stima_0("1", 2), giorno(1), None, id="pane, il giorno dopo"),
        pytest.param(stima_0("1", 2), giorno(2), "7", id="pane già finito al secondo giorno"),
        pytest.param(stima_1("1", "0.5"), giorno(1), None, id="livello 1, il giorno dopo"),
        pytest.param(stima_1("1", "0.5"), giorno(2), "7", id="livello 1, già finito"),
    ],
)
def test_da_comprare_aspetta_3_giorni_dall_acquisto_salvo_se_finito(
    stima: Stima, oggi: date, attesa: str | None
) -> None:
    risultato = da_comprare(stima, STIMATA, oggi=oggi)
    assert risultato == (None if attesa is None else Decimal(attesa))


@pytest.mark.parametrize(
    ("quantita", "unita", "attesa"),
    [
        # Decisione 5 del 3/12: kg e L al decimale più vicino, metà per eccesso.
        pytest.param("0.24", L, "0.2", id="L per difetto"),
        pytest.param("0.25", L, "0.3", id="L, metà per eccesso"),
        pytest.param("1.96", KG, "2.0", id="kg per eccesso"),
        pytest.param("0.4666666666666666666666666667", KG, "0.5", id="kg da 14/30"),
        pytest.param("0.01", KG, "0.1", id="kg, mai 0"),
        pytest.param("0.04", L, "0.1", id="L, mai 0"),
        # `pezzo` per eccesso all'intero.
        pytest.param("2", PEZZO, "2", id="pezzi interi"),
        pytest.param("2.1", PEZZO, "3", id="pezzi per eccesso"),
        pytest.param("0.2", PEZZO, "1", id="pezzi, mai 0"),
        # Residuo del magazzino: 0 resta 0 («probabilmente finito»).
        pytest.param("0", KG, "0.0", id="residuo 0 kg"),
        pytest.param("0", PEZZO, "0", id="residuo 0 pezzi"),
    ],
)
def test_arrotonda_quantita(quantita: str, unita: UnitaBase, attesa: str) -> None:
    arrotondata = arrotonda_quantita(Decimal(quantita), unita)
    assert arrotondata == Decimal(attesa)
    assert arrotondata.as_tuple().exponent == Decimal(attesa).as_tuple().exponent


@pytest.mark.parametrize(
    ("livello", "numero_acquisti", "attesa"),
    [
        # Decisione del 3/12 (`soglie_dati`, SPEC §2.3): consumo affidabile da 3 acquisti.
        pytest.param(0, 1, True, id="livello 0"),
        pytest.param(1, 2, True, id="livello 1 con 2 acquisti: ≈ e stima provvisoria"),
        pytest.param(1, 3, False, id="livello 1 con 3 acquisti: solo ≈"),
        pytest.param(1, 5, False, id="livello 1 con 5 acquisti"),
        # Revisione, difetto 5: acquisti ravvicinati restano al livello 0, sempre provvisorio.
        pytest.param(0, 2, True, id="livello 0 con 2 acquisti ravvicinati"),
        pytest.param(0, 3, True, id="livello 0 con 3 acquisti in una settimana"),
    ],
)
def test_stima_provvisoria_al_livello_0_o_sotto_i_3_acquisti(
    livello: int, numero_acquisti: int, attesa: bool
) -> None:
    assert stima_provvisoria(livello, numero_acquisti) is attesa


def test_yogurt_comprato_lunedi_e_mercoledi_va_in_lista_per_la_durata_non_per_il_tasso() -> None:
    # 4 pezzi lunedì 16/11 e 4 mercoledì 18/11, durata 10 giorni: livello 0 con 8 pezzi. In
    # lista 8 × 14 / 10 = 11,2 → 12 pezzi, non 2 al giorno × 14 = 28.
    yogurt = GruppoDaStimare(STIMATA, 10, "yogurt e dessert")
    stima = stima_del_gruppo(
        yogurt, [Acquisto(date(2026, 11, 16), Decimal(4)), Acquisto(date(2026, 11, 18), Decimal(4))]
    )
    assert stima is not None

    quantita = da_comprare(stima, STIMATA, oggi=date(2026, 11, 21))

    assert stima.livello == 0
    assert quantita is not None
    assert arrotonda_quantita(quantita, PEZZO) == 12


def test_acqua_9_litri_sabato_e_domenica_lunedi_non_e_finita_ne_in_lista() -> None:
    acqua = GruppoDaStimare(NON_DEPERIBILE, None, "acqua e bibite")
    stima = stima_del_gruppo(
        acqua, [Acquisto(date(2026, 11, 21), Decimal(9)), Acquisto(date(2026, 11, 22), Decimal(9))]
    )
    assert stima is not None
    lunedi = date(2026, 11, 23)

    assert scorta(stima, NON_DEPERIBILE, oggi=lunedi) == Scorta(NON_STIMABILE, None, None)
    assert da_comprare(stima, NON_DEPERIBILE, oggi=lunedi) is None
    assert stima_provvisoria(stima.livello, 2) is True
