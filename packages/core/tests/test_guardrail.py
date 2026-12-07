"""Regole di ammissione dei guardrail (spec guardrail S4, ADR 0030): funzioni pure, ai bordi."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_core.guardrail import (
    CARICAMENTI_ORA,
    FINESTRA_CARICAMENTI,
    QUOTA_DEMO_JOB,
    TETTO_GLOBALE_USD,
    TETTO_UTENTE_USD,
    TIPI_CARICAMENTO,
    TIPI_JOB_LLM,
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
    job_llm_oggi: int = 0,
    caricamenti: int = 0,
    primo_caricamento: datetime | None = None,
) -> Consumo:
    return Consumo(
        spesa_utente=D(spesa_utente),
        spesa_globale=D(spesa_globale),
        job_llm_oggi=job_llm_oggi,
        caricamenti_ultima_ora=caricamenti,
        primo_caricamento=primo_caricamento,
    )


def test_i_limiti_sono_quelli_della_spec() -> None:
    assert D("0.50") == TETTO_UTENTE_USD
    assert D("2.00") == TETTO_GLOBALE_USD
    assert QUOTA_DEMO_JOB == 30
    assert CARICAMENTI_ORA == 10
    assert timedelta(minutes=60) == FINESTRA_CARICAMENTI


def test_i_tipi_llm_sono_i_sei_che_chiamano_un_provider() -> None:
    assert {
        "estrazione_scontrino",
        "matching_scontrino",
        "preparazione_volantino",
        "estrazione_pagina_volantino",
        "matching_volantino",
        "matching_offerte_valide",
    } == TIPI_JOB_LLM
    assert {"estrazione_scontrino", "preparazione_volantino"} == TIPI_CARICAMENTO
    assert TIPI_CARICAMENTO <= TIPI_JOB_LLM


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
    esito = ammissione(_consumo(job_llm_oggi=oggi), Richiesta(job_llm=richiesti), demo=True)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert esito == Rifiutato(Motivo.QUOTA_DEMO, spesa=D(0), job_richiesti=richiesti)


def test_la_quota_demo_non_vale_per_gli_altri_utenti() -> None:
    assert ammissione(_consumo(job_llm_oggi=300), Richiesta(job_llm=40), demo=False) == Ammesso()


def test_la_demo_e_soggetta_anche_ai_tetti_di_spesa_prima_della_quota() -> None:
    esito = ammissione(_consumo(spesa_utente="0.50", job_llm_oggi=30), RIPROVA, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE


def test_la_quota_demo_viene_prima_dei_caricamenti() -> None:
    consumo = _consumo(job_llm_oggi=30, caricamenti=10, primo_caricamento=ADESSO)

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
