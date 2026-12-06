"""Magazzino completo: lotti, consumi osservati, feedback, livello 2, scadenza a mano (spec
magazzino-completo, ticket 01; ADR 0029).

Funzioni pure: «oggi» è un argomento, niente database. I valori attesi sono fatti a mano.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core.enumerazioni import LivelloConfidenza, TipoDurata, TipoFeedback
from spesometro_core.magazzino import (
    GIORNI_DEL_LOTTO,
    Acquisto,
    ConsumoOsservato,
    Feedback,
    GruppoDaStimare,
    Lotto,
    Scorta,
    StatoScorta,
    Stima,
    consumi_osservati,
    da_comprare,
    feedback_contabili,
    fuori_dalla_lista,
    lotti,
    media_esponenziale,
    sarebbe_il_secondo,
    scorta,
    stima_del_gruppo,
    stima_provvisoria,
)

STIMATA, REALE = TipoDurata.DURATA_STIMATA, TipoDurata.SCADENZA_REALE
NON_DEPERIBILE = TipoDurata.NON_DEPERIBILE
IN_CASA, FINITO = StatoScorta.IN_CASA, StatoScorta.PROBABILMENTE_FINITO
NON_STIMABILE = StatoScorta.NON_STIMABILE
ANCORA, FINITO_FB = TipoFeedback.NE_HO_ANCORA, TipoFeedback.FINITO

LATTE = GruppoDaStimare(STIMATA, None, "latte e panna")  # durata della categoria: 7
CARNE = GruppoDaStimare(REALE, None, "carne fresca")
PASTA = GruppoDaStimare(NON_DEPERIBILE, None, "pasta, riso e cereali")


def nov(giorno: int) -> date:
    return date(2026, 11, giorno)


def dic(giorno: int) -> date:
    return date(2026, 12, giorno)


def acquisto(giorno: date, quantita: str) -> Acquisto:
    return Acquisto(giorno, Decimal(quantita))


# --- Lotti -----------------------------------------------------------------------------------


def test_acquisti_a_meno_di_3_giorni_dal_primo_del_lotto_si_sommano() -> None:
    # Sabato 21, lunedì 23 (2 giorni dal 21): un lotto. Martedì 24 è a 3 giorni dal 21: lotto
    # nuovo, e giovedì 25 è a 1 giorno dal 24: con lui.
    acquisti = [
        acquisto(nov(21), "1"),
        acquisto(nov(23), "2"),
        acquisto(nov(24), "1"),
        acquisto(nov(25), "1"),
    ]

    risultato = lotti(acquisti)

    assert GIORNI_DEL_LOTTO == 3
    assert risultato == (
        Lotto((acquisti[0], acquisti[1])),
        Lotto((acquisti[2], acquisti[3])),
    )
    assert [(lot.primo_giorno, lot.quantita) for lot in risultato] == [
        (nov(21), Decimal(3)),
        (nov(24), Decimal(2)),
    ]


def test_il_lotto_si_misura_dal_primo_giorno_non_dall_ultimo_acquisto() -> None:
    # 1, 3, 5: il 5 è a 2 giorni dal 3 ma a 4 dal primo giorno del lotto (1): lotto nuovo.
    assert [lot.primo_giorno for lot in lotti([acquisto(nov(d), "1") for d in (1, 3, 5)])] == [
        nov(1),
        nov(5),
    ]


def test_senza_acquisti_nessun_lotto() -> None:
    assert lotti([]) == ()


# --- Consumi osservati -----------------------------------------------------------------------


def test_consumi_osservati_da_lotti_e_feedback_in_ordine_di_data() -> None:
    # Lotti: 1/11 + 3/11 (3 L), 10/11 (2 L), 20/11 (1 L).
    acquisti = [
        acquisto(nov(1), "2"),
        acquisto(nov(3), "1"),
        acquisto(nov(10), "2"),
        acquisto(nov(20), "1"),
    ]
    feedback = [
        # «È finito» il 15/11: lotto del 10/11, 2 L in 5 giorni → 2/5.
        Feedback(nov(15), FINITO_FB),
        # «Ne ho ancora» il 10/11, giorno d'inizio di un lotto: riguarda la scorta comprata
        # prima, il lotto del 1/11 (3 L, g = 9) → 3/(9 + 7) = 3/16, dopo il consumo tra lotti
        # dello stesso giorno.
        Feedback(nov(10), ANCORA),
        # Prima di ogni acquisto: non conta.
        Feedback(date(2026, 10, 31), FINITO_FB),
    ]

    assert consumi_osservati(acquisti, feedback) == (
        ConsumoOsservato(nov(10), Decimal(3) / Decimal(9)),  # 3 L dal 1/11 al 10/11
        ConsumoOsservato(nov(10), Decimal("0.1875")),
        ConsumoOsservato(nov(15), Decimal("0.4")),
        ConsumoOsservato(nov(20), Decimal("0.2")),  # 2 L dal 10/11 al 20/11
    )


def test_il_feedback_conta_solo_gli_acquisti_del_lotto_prima_del_suo_giorno() -> None:
    # Lotto 1/11 + 3/11; «È finito» il 2/11: in casa c'era solo il litro del 1/11, g = 1. Il 3/11
    # (giorno del secondo acquisto del lotto) vale lo stesso: la spesa del 3/11 viene dopo.
    acquisti = [acquisto(nov(1), "1"), acquisto(nov(3), "1")]

    assert consumi_osservati(acquisti, [Feedback(nov(2), FINITO_FB)]) == (
        ConsumoOsservato(nov(2), Decimal(1)),
    )
    assert consumi_osservati(acquisti, [Feedback(nov(3), FINITO_FB)]) == (
        ConsumoOsservato(nov(3), Decimal("0.5")),
    )


def test_un_feedback_il_giorno_di_un_lotto_nuovo_riguarda_il_lotto_prima() -> None:
    # Lotti 1/11 (2 L) e 8/11 (1 L). «È finito» l'8/11 (la mattina, poi la spesa): 2 L in 7
    # giorni, come il consumo tra i due lotti, non 1 L in 1 giorno.
    acquisti = [acquisto(nov(1), "2"), acquisto(nov(8), "1")]

    assert consumi_osservati(acquisti, [Feedback(nov(8), FINITO_FB)]) == (
        ConsumoOsservato(nov(8), Decimal(2) / Decimal(7)),
        ConsumoOsservato(nov(8), Decimal(2) / Decimal(7)),
    )


def test_feedback_contabili_solo_con_un_acquisto_in_un_giorno_prima() -> None:
    acquisti = [acquisto(nov(10), "1")]
    prima, stesso, dopo = (
        Feedback(nov(9), FINITO_FB),
        Feedback(nov(10), ANCORA),
        Feedback(nov(12), FINITO_FB),
    )

    # Lo stesso giorno del primo acquisto non conta: riguarda una scorta mai comprata.
    assert feedback_contabili(acquisti, [prima, stesso, dopo]) == (dopo,)
    assert feedback_contabili([], [stesso]) == ()


def test_media_esponenziale_a_mano() -> None:
    # 0,2 → 0,3 × 0,4 + 0,7 × 0,2 = 0,26 → 0,3 × 0,1 + 0,7 × 0,26 = 0,212.
    consumi = [
        ConsumoOsservato(nov(d), Decimal(t)) for d, t in ((1, "0.2"), (2, "0.4"), (3, "0.1"))
    ]

    assert media_esponenziale(consumi) == Decimal("0.212")
    assert media_esponenziale([]) is None


# --- Livelli ---------------------------------------------------------------------------------


def test_due_feedback_danno_il_livello_2_con_la_media_esponenziale() -> None:
    # Un acquisto di 2 L il 1/12. «Ne ho ancora» il 4/12: 2 / (3 + 7) = 0,2. «È finito» il 6/12:
    # 2 / 5 = 0,4. Media: 0,3 × 0,4 + 0,7 × 0,2 = 0,26.
    stima = stima_del_gruppo(
        LATTE,
        [acquisto(dic(1), "2")],
        [Feedback(dic(6), FINITO_FB), Feedback(dic(4), ANCORA)],
    )

    assert stima == Stima(
        livello=2,
        livello_confidenza=LivelloConfidenza.ALTA,
        data_ultimo_acquisto=dic(1),
        quantita_ultimo_acquisto=Decimal(2),
        tasso_consumo=Decimal("0.26"),
        durata_stimata_giorni=None,
        finito_il=dic(6),
    )


def test_quattro_acquisti_e_un_feedback_entrano_tutti_nella_media() -> None:
    # Lotti 1/11, 8/11, 15/11, 22/11 da 1 L: consumi 1/7, 1/7, 1/7. «È finito» il 27/11 sul lotto
    # del 22/11: 1/5 = 0,2. Media: 1/7 per i primi tre, poi 0,3 × 0,2 + 0,7 × 1/7 = 0,16.
    acquisti = [acquisto(nov(d), "1") for d in (1, 8, 15, 22)]

    stima = stima_del_gruppo(LATTE, acquisti, [Feedback(nov(27), FINITO_FB)])

    assert stima is not None
    assert stima.livello == 2
    assert stima.tasso_consumo is not None
    assert abs(stima.tasso_consumo - Decimal("0.16")) < Decimal("1E-20")


def test_tre_acquisti_ravvicinati_restano_sotto_il_livello_2() -> None:
    # 4 acquisti ma in 6 giorni: livello 0 come in ADR 0022 (punto 8).
    stima = stima_del_gruppo(LATTE, [acquisto(nov(d), "1") for d in (1, 3, 5, 7)])

    assert stima is not None
    assert (stima.livello, stima.quantita_ultimo_acquisto) == (0, Decimal(4))


def test_un_feedback_col_tasso_degli_acquisti_da_la_media_al_livello_1() -> None:
    # Acquisti 1/11 (1 L) e 15/11 (2 L): tasso 1/14. «È finito» il 20/11: 2/5 = 0,4.
    # Tasso = 0,3 × 0,4 + 0,7 × 1/14 = 0,12 + 0,05 = 0,17.
    stima = stima_del_gruppo(
        LATTE, [acquisto(nov(1), "1"), acquisto(nov(15), "2")], [Feedback(nov(20), FINITO_FB)]
    )

    assert stima == Stima(
        livello=1,
        livello_confidenza=LivelloConfidenza.MEDIA,
        data_ultimo_acquisto=nov(15),
        quantita_ultimo_acquisto=Decimal(2),
        tasso_consumo=Decimal("0.17"),
        durata_stimata_giorni=None,
        finito_il=nov(20),
    )


def test_un_feedback_con_un_solo_lotto_da_il_livello_1_col_solo_osservato() -> None:
    # 3 L il 1/12, finiti il 7/12: 3/6 = 0,5 L al giorno, anche per un `non_deperibile`.
    stima = stima_del_gruppo(PASTA, [acquisto(dic(1), "3")], [Feedback(dic(7), FINITO_FB)])

    assert stima is not None
    assert (stima.livello, stima.livello_confidenza) == (1, LivelloConfidenza.MEDIA)
    assert (stima.tasso_consumo, stima.durata_stimata_giorni) == (Decimal("0.5"), None)


def test_un_feedback_con_acquisti_ravvicinati_usa_l_osservato_e_la_somma() -> None:
    # 2 L il 1/12 e 1 L il 4/12 (lotti diversi, ma in meno di 7 giorni: nessun tasso dagli
    # acquisti). «È finito» il 10/12 sul lotto del 4/12: 1/6. Quantità: la somma, 3 L.
    stima = stima_del_gruppo(
        LATTE, [acquisto(dic(1), "2"), acquisto(dic(4), "1")], [Feedback(dic(10), FINITO_FB)]
    )

    assert stima is not None
    assert stima.livello == 1
    assert stima.tasso_consumo == Decimal(1) / Decimal(6)
    assert (stima.data_ultimo_acquisto, stima.quantita_ultimo_acquisto) == (dic(4), Decimal(3))


def test_un_feedback_senza_acquisti_prima_non_conta_nemmeno_per_il_livello() -> None:
    # Due feedback, ma uno prima dell'unico acquisto: un solo feedback contabile → livello 1.
    stima = stima_del_gruppo(
        LATTE,
        [acquisto(nov(10), "1")],
        [Feedback(nov(5), FINITO_FB), Feedback(nov(14), FINITO_FB)],
    )

    assert stima is not None
    assert (stima.livello, stima.tasso_consumo) == (1, Decimal("0.25"))
    # Solo il feedback prima: livello 0 come senza feedback.
    solo_prima = stima_del_gruppo(LATTE, [acquisto(nov(10), "1")], [Feedback(nov(5), FINITO_FB)])
    assert solo_prima == stima_del_gruppo(LATTE, [acquisto(nov(10), "1")])


# --- Effetto sul lotto corrente --------------------------------------------------------------


@pytest.mark.parametrize(
    ("feedback", "finito_il", "in_casa_fino_al"),
    [
        pytest.param([Feedback(dic(3), FINITO_FB)], dic(3), None, id="è finito"),
        pytest.param([Feedback(dic(3), ANCORA)], None, dic(10), id="ne ho ancora: +7"),
        pytest.param(
            [Feedback(dic(5), FINITO_FB), Feedback(dic(3), ANCORA)],
            dic(5),
            None,
            id="vince il più recente: finito",
        ),
        pytest.param(
            [Feedback(dic(3), FINITO_FB), Feedback(dic(5), ANCORA)],
            None,
            dic(12),
            id="vince il più recente: ne ho ancora",
        ),
        pytest.param(
            [Feedback(dic(1), ANCORA)], None, None, id="lo stesso giorno dell'acquisto: niente"
        ),
        pytest.param(
            [Feedback(dic(1), FINITO_FB)],
            None,
            None,
            id="è finito la mattina e spesa la sera: il lotto nuovo non è finito",
        ),
        pytest.param(
            [Feedback(nov(25), FINITO_FB)], None, None, id="prima dell'ultimo acquisto: niente"
        ),
    ],
)
def test_effetto_del_feedback_sul_lotto_corrente(
    feedback: list[Feedback], finito_il: date | None, in_casa_fino_al: date | None
) -> None:
    stima = stima_del_gruppo(LATTE, [acquisto(nov(20), "1"), acquisto(dic(1), "1")], feedback)

    assert stima is not None
    assert (stima.finito_il, stima.in_casa_fino_al) == (finito_il, in_casa_fino_al)


def test_e_finito_e_acquisto_lo_stesso_giorno_non_lasciano_finito_il_lotto_nuovo() -> None:
    # 1 L il 20/11 e il 1/12; il 1/12 «È finito» la mattina e la spesa la sera. Il feedback
    # riguarda il litro del 20/11 (1/11 L al giorno, come il tasso dagli acquisti) e il litro
    # nuovo resta in casa: nessun `finito_il`, non in lista.
    stima = stima_del_gruppo(
        LATTE, [acquisto(nov(20), "1"), acquisto(dic(1), "1")], [Feedback(dic(1), FINITO_FB)]
    )

    assert stima is not None
    assert (stima.livello, stima.finito_il, stima.in_casa_fino_al) == (1, None, None)
    assert stima.tasso_consumo is not None
    assert abs(stima.tasso_consumo - Decimal(1) / Decimal(11)) < Decimal("1E-20")
    assert scorta(stima, STIMATA, oggi=dic(1)).stato is IN_CASA
    assert da_comprare(stima, STIMATA, oggi=dic(1)) is None


def stima_1(
    quantita: str,
    tasso: str,
    *,
    finito_il: date | None = None,
    in_casa_fino_al: date | None = None,
) -> Stima:
    return Stima(
        livello=1,
        livello_confidenza=LivelloConfidenza.MEDIA,
        data_ultimo_acquisto=dic(1),
        quantita_ultimo_acquisto=Decimal(quantita),
        tasso_consumo=Decimal(tasso),
        durata_stimata_giorni=None,
        finito_il=finito_il,
        in_casa_fino_al=in_casa_fino_al,
    )


def test_e_finito_da_il_gruppo_per_finito_e_lo_mette_subito_in_lista() -> None:
    # 1 L a 0,1 L al giorno finirebbe il 11/12; «È finito» il 3/12.
    stima = stima_1("1", "0.1", finito_il=dic(3))

    assert scorta(stima, STIMATA, oggi=dic(2)) == Scorta(IN_CASA, Decimal("0.9"), dic(3))
    assert scorta(stima, STIMATA, oggi=dic(3)) == Scorta(FINITO, Decimal(0), dic(3))
    # Due giorni dopo l'acquisto (dentro l'attesa) ma probabilmente finito: 0,1 × 14 = 1,4.
    assert da_comprare(stima, STIMATA, oggi=dic(3)) == Decimal("1.4")


def test_e_finito_su_un_non_deperibile_al_livello_0_da_una_fine() -> None:
    stima = Stima(
        livello=0,
        livello_confidenza=LivelloConfidenza.BASSA,
        data_ultimo_acquisto=dic(1),
        quantita_ultimo_acquisto=Decimal(1),
        tasso_consumo=None,
        durata_stimata_giorni=None,
        finito_il=dic(4),
    )

    assert scorta(stima, NON_DEPERIBILE, oggi=dic(3)) == Scorta(IN_CASA, None, dic(4))
    assert scorta(stima, NON_DEPERIBILE, oggi=dic(4)) == Scorta(FINITO, None, dic(4))


def test_ne_ho_ancora_tiene_in_casa_e_fuori_lista_fino_al_giorno_escluso() -> None:
    # 1 L a 0,3 L al giorno: finito dal 5/12 per il tasso. «Ne ho ancora» → in casa fino all'8/12.
    stima = stima_1("1", "0.3", in_casa_fino_al=dic(8))

    # In casa anche se il tasso lo darebbe finito: il residuo non si sa.
    assert scorta(stima, STIMATA, oggi=dic(6)) == Scorta(IN_CASA, None, dic(8))
    assert da_comprare(stima, STIMATA, oggi=dic(7)) is None
    # Dall'8/12 torna la stima: finito, in lista con 0,3 × 14 = 4,2.
    assert scorta(stima, STIMATA, oggi=dic(8)) == Scorta(FINITO, Decimal(0), dic(8))
    assert da_comprare(stima, STIMATA, oggi=dic(8)) == Decimal("4.2")


def test_ne_ho_ancora_non_accorcia_una_scorta_che_dura_di_piu() -> None:
    # 10 L a 0,1 L al giorno: fine il 10/3; «Ne ho ancora» fino all'8/12 non la anticipa.
    stima = stima_1("10", "0.1", in_casa_fino_al=dic(8))

    assert scorta(stima, STIMATA, oggi=dic(5)) == Scorta(
        IN_CASA, Decimal("9.6"), dic(1) + timedelta(days=100)
    )


def test_ne_ho_ancora_toglie_dalla_lista_anche_un_gruppo_che_ci_sarebbe() -> None:
    # 1 L a 0,1 L al giorno: il 5/12 resta 0,6 L ≤ 0,7 L di una settimana → in lista; dopo
    # «Ne ho ancora» no, fino all'8/12 escluso.
    assert da_comprare(stima_1("1", "0.1"), STIMATA, oggi=dic(5)) is not None
    assert da_comprare(stima_1("1", "0.1", in_casa_fino_al=dic(8)), STIMATA, oggi=dic(5)) is None


# --- Scadenza inserita a mano ----------------------------------------------------------------


def test_scadenza_al_livello_0_da_la_durata_fino_alla_scadenza_compresa() -> None:
    # 0,5 kg il 1/12, scade il 5/12: durata 5 giorni, finito dal 6/12.
    stima = stima_del_gruppo(CARNE, [acquisto(dic(1), "0.5")], scadenza_reale=dic(5))

    assert stima is not None
    assert (stima.livello, stima.durata_stimata_giorni, stima.scadenza_reale) == (0, 5, dic(5))
    assert scorta(stima, REALE, oggi=dic(5)) == Scorta(IN_CASA, None, dic(6))
    assert scorta(stima, REALE, oggi=dic(6)) == Scorta(FINITO, None, dic(6))
    # In lista dal 4/12 (dopo l'attesa, fine entro una settimana) con l'ultimo acquisto.
    assert da_comprare(stima, REALE, oggi=dic(4)) == Decimal("0.5")


@pytest.mark.parametrize(
    ("gruppo", "scadenza"),
    [
        pytest.param(CARNE, nov(30), id="prima dell'ultimo acquisto: confezione vecchia"),
        pytest.param(LATTE, dic(20), id="gruppo non a scadenza reale"),
    ],
)
def test_scadenza_ignorata(gruppo: GruppoDaStimare, scadenza: date) -> None:
    stima = stima_del_gruppo(gruppo, [acquisto(dic(1), "1")], scadenza_reale=scadenza)

    assert stima == stima_del_gruppo(gruppo, [acquisto(dic(1), "1")])


def test_scadenza_al_livello_1_anticipa_la_fine_al_giorno_dopo() -> None:
    # 1 kg il 1/11 e il 21/11: tasso 1/20 = 0,05, fine l'11/12. Scade il 24/11: finito dal 25/11.
    stima = stima_del_gruppo(
        CARNE, [acquisto(nov(1), "1"), acquisto(nov(21), "1")], scadenza_reale=nov(24)
    )

    assert stima is not None
    assert (stima.livello, stima.tasso_consumo) == (1, Decimal("0.05"))
    assert scorta(stima, REALE, oggi=nov(24)) == Scorta(IN_CASA, Decimal("0.85"), nov(25))
    assert scorta(stima, REALE, oggi=nov(25)) == Scorta(FINITO, Decimal(0), nov(25))
    # Il 24/11 restano 0,85 kg, oltre la settimana: fuori; dal 25/11 finito, 0,05 × 14 = 0,7.
    assert da_comprare(stima, REALE, oggi=nov(24)) is None
    assert da_comprare(stima, REALE, oggi=nov(25)) == Decimal("0.7")


def test_una_scadenza_lontana_non_allunga_la_stima() -> None:
    # Scadenza al 31/12 per carne che finisce l'11/12 per il tasso: la fine resta l'11/12.
    stima = stima_del_gruppo(
        CARNE, [acquisto(nov(1), "1"), acquisto(nov(21), "1")], scadenza_reale=dic(31)
    )

    assert stima is not None
    assert scorta(stima, REALE, oggi=dic(1)).fine_stimata == dic(11)


# --- Due «Ne ho ancora» di seguito, «Non lo compro più», stima provvisoria -------------------


@pytest.mark.parametrize(
    ("feedback", "ultimo_acquisto", "atteso"),
    [
        pytest.param([], dic(1), False, id="nessun feedback"),
        pytest.param([Feedback(dic(3), ANCORA)], dic(1), True, id="ne ho ancora dopo l'acquisto"),
        pytest.param([Feedback(dic(1), ANCORA)], dic(1), False, id="spesa lo stesso giorno, dopo"),
        pytest.param(
            [Feedback(nov(28), ANCORA)], dic(1), False, id="ricomprato dopo il ne ho ancora"
        ),
        pytest.param([Feedback(dic(3), FINITO_FB)], dic(1), False, id="l'ultimo è un finito"),
        pytest.param(
            [Feedback(dic(4), ANCORA), Feedback(dic(3), FINITO_FB)],
            dic(1),
            True,
            id="conta il più recente per giorno",
        ),
        pytest.param(
            [Feedback(dic(3), ANCORA), Feedback(dic(3), FINITO_FB)],
            dic(1),
            False,
            id="stesso giorno: l'ultimo nell'ordine",
        ),
        pytest.param([Feedback(dic(3), ANCORA)], None, True, id="senza acquisti"),
    ],
)
def test_sarebbe_il_secondo_ne_ho_ancora(
    feedback: list[Feedback], ultimo_acquisto: date | None, atteso: bool
) -> None:
    assert sarebbe_il_secondo(feedback, ultimo_acquisto) is atteso


@pytest.mark.parametrize(
    ("dal", "ultimo_acquisto", "atteso"),
    [
        pytest.param(None, dic(1), False, id="nessuna scelta"),
        pytest.param(dic(3), dic(1), True, id="non ricomprato"),
        pytest.param(dic(3), dic(3), True, id="acquisto lo stesso giorno: resta fuori"),
        pytest.param(dic(3), dic(4), False, id="ricomprato dopo: torna"),
        pytest.param(dic(3), None, True, id="senza acquisti"),
    ],
)
def test_fuori_dalla_lista(dal: date | None, ultimo_acquisto: date | None, atteso: bool) -> None:
    assert fuori_dalla_lista(dal, ultimo_acquisto) is atteso


@pytest.mark.parametrize(
    ("livello", "acquisti", "feedback", "atteso"),
    [
        pytest.param(0, 1, 0, True, id="livello 0"),
        pytest.param(1, 2, 0, True, id="livello 1, 2 acquisti senza feedback"),
        pytest.param(1, 2, 1, False, id="livello 1, 2 acquisti e un feedback"),
        pytest.param(1, 1, 1, False, id="livello 1 da un feedback"),
        pytest.param(1, 3, 0, False, id="livello 1, 3 acquisti"),
        pytest.param(2, 1, 2, False, id="livello 2 da feedback"),
        pytest.param(2, 4, 0, False, id="livello 2 da acquisti"),
    ],
)
def test_stima_provvisoria_coi_feedback(
    livello: int, acquisti: int, feedback: int, atteso: bool
) -> None:
    assert stima_provvisoria(livello, acquisti, feedback) is atteso
