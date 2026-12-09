"""Regole di ammissione dei guardrail (spec guardrail S4, ADR 0030): funzioni pure, ai bordi."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_core.guardrail import (
    CARICAMENTI_ORA,
    DOMANDA_IN_CHAT,
    FINESTRA_CARICAMENTI,
    FUORI_QUOTA,
    QUOTA_DEMO_DOMANDE,
    QUOTA_DEMO_JOB,
    TETTO_GLOBALE_USD,
    TETTO_UTENTE_USD,
    TIPI_CARICAMENTO,
    TIPI_JOB_LLM,
    TIPI_JOB_QUOTA,
    Ammesso,
    Consumo,
    Motivo,
    Richiesta,
    Rifiutato,
    ammissione,
    giorno_italiano,
    messaggio_rifiuto,
)

D = Decimal
ADESSO = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
CARICAMENTO = Richiesta(job_llm=1, caricamento=True)
RIPROVA = Richiesta(job_llm=1)


def _consumo(
    *,
    spesa_utente: str = "0",
    spesa_globale: str = "0",
    job_quota_oggi: int = 0,
    caricamenti: int = 0,
    primo_caricamento: datetime | None = None,
    domande: int = 0,
) -> Consumo:
    return Consumo(
        spesa_utente=D(spesa_utente),
        spesa_globale=D(spesa_globale),
        job_quota_oggi=job_quota_oggi,
        caricamenti_ultima_ora=caricamenti,
        primo_caricamento=primo_caricamento,
        domande_oggi=domande,
    )


def test_i_limiti_sono_quelli_della_spec() -> None:
    assert D("0.50") == TETTO_UTENTE_USD
    assert D("2.00") == TETTO_GLOBALE_USD
    assert QUOTA_DEMO_JOB == 30
    assert QUOTA_DEMO_DOMANDE == 40
    assert CARICAMENTI_ORA == 10
    assert timedelta(minutes=60) == FINESTRA_CARICAMENTI


def test_i_tipi_llm_sono_i_sette_che_chiamano_un_modello() -> None:
    assert {
        "estrazione_scontrino",
        "matching_scontrino",
        "preparazione_volantino",
        "estrazione_pagina_volantino",
        "matching_volantino",
        "matching_offerte_valide",
        "embedding_offerte",
    } == TIPI_JOB_LLM
    assert {"estrazione_scontrino", "preparazione_volantino"} == TIPI_CARICAMENTO
    assert TIPI_CARICAMENTO <= TIPI_JOB_LLM


def test_la_quota_conta_solo_i_lavori_dei_caricamenti() -> None:
    assert {
        "estrazione_scontrino",
        "preparazione_volantino",
        "estrazione_pagina_volantino",
    } == TIPI_JOB_QUOTA
    assert TIPI_CARICAMENTO <= TIPI_JOB_QUOTA <= TIPI_JOB_LLM


def test_riprova_e_riabbina_passano_anche_a_quota_piena() -> None:
    assert ammissione(_consumo(job_quota_oggi=30), FUORI_QUOTA, demo=True) == Ammesso()


def test_riprova_e_riabbina_restano_sotto_i_tetti_di_spesa() -> None:
    esito = ammissione(_consumo(spesa_utente="0.50"), FUORI_QUOTA, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE


def test_senza_consumo_si_e_ammessi() -> None:
    assert ammissione(_consumo(), CARICAMENTO, demo=False) == Ammesso()


# --- Tetti di spesa: valgono quando la spesa ha già raggiunto il tetto ------------------------


@pytest.mark.parametrize(("spesa", "ammesso"), [("0.4999", True), ("0.50", False), ("0.51", False)])
def test_tetto_utente_al_bordo(spesa: str, ammesso: bool) -> None:
    esito = ammissione(_consumo(spesa_utente=spesa, spesa_globale=spesa), RIPROVA, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert esito.motivo is Motivo.TETTO_UTENTE


@pytest.mark.parametrize(("spesa", "ammesso"), [("1.99", True), ("2.00", False)])
def test_tetto_globale_al_bordo(spesa: str, ammesso: bool) -> None:
    esito = ammissione(_consumo(spesa_globale=spesa), RIPROVA, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert esito.motivo is Motivo.TETTO_GLOBALE


def test_il_tetto_globale_viene_prima_di_quello_dell_utente() -> None:
    esito = ammissione(_consumo(spesa_utente="0.50", spesa_globale="2.00"), RIPROVA, demo=False)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_GLOBALE


def test_il_rifiuto_per_spesa_porta_la_spesa() -> None:
    esito = ammissione(_consumo(spesa_utente="0.62", spesa_globale="1.10"), RIPROVA, demo=False)

    assert esito == Rifiutato(Motivo.TETTO_UTENTE, spesa=D("0.62"), job_richiesti=1)


# --- Quota demo: Job di oggi + Job dell'azione > 30 -------------------------------------------


@pytest.mark.parametrize(
    ("oggi", "richiesti", "ammesso"),
    [(29, 1, True), (30, 1, False), (25, 5, True), (25, 6, False), (0, 31, False)],
)
def test_quota_demo_al_bordo(oggi: int, richiesti: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(job_quota_oggi=oggi), Richiesta(job_llm=richiesti), demo=True)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert esito == Rifiutato(Motivo.QUOTA_DEMO, spesa=D(0), job_richiesti=richiesti)


def test_la_quota_demo_non_vale_per_gli_altri_utenti() -> None:
    assert ammissione(_consumo(job_quota_oggi=300), Richiesta(job_llm=40), demo=False) == Ammesso()


def test_la_demo_e_soggetta_anche_ai_tetti_di_spesa_prima_della_quota() -> None:
    esito = ammissione(_consumo(spesa_utente="0.50", job_quota_oggi=30), RIPROVA, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE


def test_la_quota_demo_viene_prima_dei_caricamenti() -> None:
    consumo = _consumo(job_quota_oggi=30, caricamenti=10, primo_caricamento=ADESSO)

    esito = ammissione(consumo, CARICAMENTO, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.QUOTA_DEMO


# --- Caricamenti all'ora: già ≥ 10 nell'ultima ora --------------------------------------------


@pytest.mark.parametrize(("caricamenti", "ammesso"), [(9, True), (10, False), (11, False)])
def test_caricamenti_all_ora_al_bordo(caricamenti: int, ammesso: bool) -> None:
    primo = ADESSO - timedelta(minutes=42)
    consumo = _consumo(caricamenti=caricamenti, primo_caricamento=primo)

    esito = ammissione(consumo, CARICAMENTO, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert esito == Rifiutato(
            Motivo.CARICAMENTI,
            spesa=D(0),
            job_richiesti=1,
            riprova_alle=primo + timedelta(minutes=60),
        )


def test_la_demo_e_soggetta_anche_ai_caricamenti() -> None:
    consumo = _consumo(caricamenti=10, primo_caricamento=ADESSO)

    esito = ammissione(consumo, CARICAMENTO, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.CARICAMENTI


def test_la_conferma_di_un_volantino_non_conta_come_caricamento() -> None:
    consumo = _consumo(caricamenti=10, primo_caricamento=ADESSO)

    assert ammissione(consumo, Richiesta(job_llm=12), demo=False) == Ammesso()


def test_riprova_e_riabbina_non_contano_come_caricamento() -> None:
    consumo = _consumo(caricamenti=15, primo_caricamento=ADESSO)

    assert ammissione(consumo, RIPROVA, demo=True) == Ammesso()


# --- Domanda in chat: tetti di spesa, poi 40 domande al giorno per la demo ------------------


def test_la_domanda_in_chat_non_accoda_job_e_non_e_un_caricamento() -> None:
    assert Richiesta(job_llm=0, caricamento=False, domanda_chat=True) == DOMANDA_IN_CHAT


@pytest.mark.parametrize(("domande", "ammesso"), [(0, True), (39, True), (40, False), (41, False)])
def test_quota_demo_delle_domande_al_bordo(domande: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(domande=domande), DOMANDA_IN_CHAT, demo=True)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert esito == Rifiutato(Motivo.QUOTA_DEMO_DOMANDE, spesa=D(0), job_richiesti=0)


def test_la_quota_delle_domande_non_vale_per_gli_altri_utenti() -> None:
    assert ammissione(_consumo(domande=400), DOMANDA_IN_CHAT, demo=False) == Ammesso()


@pytest.mark.parametrize("demo", [False, True])
def test_le_domande_non_contano_nella_quota_dei_job_ne_nei_caricamenti(demo: bool) -> None:
    consumo = _consumo(job_quota_oggi=31, caricamenti=12, primo_caricamento=ADESSO, domande=39)

    assert ammissione(consumo, DOMANDA_IN_CHAT, demo=demo) == Ammesso()


def test_le_domande_della_demo_non_consumano_la_quota_dei_job() -> None:
    # 40 domande fatte, 29 lavori: un caricamento passa ancora.
    consumo = _consumo(job_quota_oggi=29, domande=40)

    assert ammissione(consumo, CARICAMENTO, demo=True) == Ammesso()


@pytest.mark.parametrize(
    ("spesa_utente", "spesa_globale", "motivo"),
    [("0.50", "0.50", Motivo.TETTO_UTENTE), ("0.10", "2.00", Motivo.TETTO_GLOBALE)],
)
def test_la_domanda_rispetta_i_tetti_di_spesa(
    spesa_utente: str, spesa_globale: str, motivo: Motivo
) -> None:
    consumo = _consumo(spesa_utente=spesa_utente, spesa_globale=spesa_globale)

    esito = ammissione(consumo, DOMANDA_IN_CHAT, demo=False)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is motivo


def test_per_la_demo_i_tetti_vengono_prima_della_quota_delle_domande() -> None:
    esito = ammissione(_consumo(spesa_utente="0.50", domande=40), DOMANDA_IN_CHAT, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE


# --- Messaggi ---------------------------------------------------------------------------------


def test_messaggio_del_tetto_globale() -> None:
    rifiuto = Rifiutato(Motivo.TETTO_GLOBALE, spesa=D("2.10"), job_richiesti=1)

    assert messaggio_rifiuto(rifiuto) == (
        "Spesometro ha raggiunto il limite di spesa di oggi per tutti. Riprova domani."
    )


def test_messaggio_del_tetto_utente() -> None:
    rifiuto = Rifiutato(Motivo.TETTO_UTENTE, spesa=D("0.51"), job_richiesti=1)

    assert messaggio_rifiuto(rifiuto) == (
        "Hai raggiunto il limite di spesa di oggi (0,50 $). Riprova domani."
    )


def test_messaggio_della_quota_demo_con_i_lavori_chiesti() -> None:
    rifiuto = Rifiutato(Motivo.QUOTA_DEMO, spesa=D(0), job_richiesti=12)

    assert messaggio_rifiuto(rifiuto) == (
        "L'account demo ha usato i 30 lavori di oggi (questo ne chiede 12). Riprova domani."
    )


def test_messaggio_della_quota_delle_domande() -> None:
    rifiuto = Rifiutato(Motivo.QUOTA_DEMO_DOMANDE, spesa=D(0), job_richiesti=0)

    assert messaggio_rifiuto(rifiuto) == (
        "L'account demo ha fatto le 40 domande di oggi. Riprova domani."
    )


@pytest.mark.parametrize(
    ("riprova_alle", "orario"),
    [
        # Inverno: UTC+1.
        (datetime(2026, 12, 7, 15, 42, tzinfo=UTC), "16:42"),
        # Estate: UTC+2.
        (datetime(2026, 7, 1, 21, 5, tzinfo=UTC), "23:05"),
        # Oltre la mezzanotte italiana.
        (datetime(2026, 12, 7, 23, 30, tzinfo=UTC), "00:30"),
    ],
)
def test_messaggio_dei_caricamenti_con_l_orario_italiano(
    riprova_alle: datetime, orario: str
) -> None:
    rifiuto = Rifiutato(Motivo.CARICAMENTI, spesa=D(0), job_richiesti=1, riprova_alle=riprova_alle)

    assert messaggio_rifiuto(rifiuto) == (
        f"Hai caricato 10 file nell'ultima ora. Puoi riprovare alle {orario}."
    )


def test_senza_orario_i_caricamenti_dicono_riprova_piu_tardi() -> None:
    rifiuto = Rifiutato(Motivo.CARICAMENTI, spesa=D(0), job_richiesti=1)

    assert messaggio_rifiuto(rifiuto) == (
        "Hai caricato 10 file nell'ultima ora. Riprova più tardi."
    )


# --- Giorno italiano come intervallo UTC ------------------------------------------------------


def test_il_giorno_italiano_d_inverno_va_dalle_23_utc_alle_23_utc() -> None:
    assert giorno_italiano(datetime(2026, 12, 7, 15, 0, tzinfo=UTC)) == (
        datetime(2026, 12, 6, 23, 0, tzinfo=UTC),
        datetime(2026, 12, 7, 23, 0, tzinfo=UTC),
    )


def test_alle_23_30_utc_d_inverno_in_italia_e_gia_domani() -> None:
    inizio, _ = giorno_italiano(datetime(2026, 12, 7, 23, 30, tzinfo=UTC))

    assert inizio == datetime(2026, 12, 7, 23, 0, tzinfo=UTC)


def test_il_giorno_del_cambio_all_ora_legale_dura_23_ore() -> None:
    inizio, fine = giorno_italiano(datetime(2026, 3, 29, 12, 0, tzinfo=UTC))

    assert inizio == datetime(2026, 3, 28, 23, 0, tzinfo=UTC)
    assert fine == datetime(2026, 3, 29, 22, 0, tzinfo=UTC)


def test_il_giorno_del_ritorno_all_ora_solare_dura_25_ore() -> None:
    inizio, fine = giorno_italiano(datetime(2026, 10, 25, 12, 0, tzinfo=UTC))

    assert inizio == datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
    assert fine == datetime(2026, 10, 25, 23, 0, tzinfo=UTC)
