"""Regole di ammissione dei guardrail (spec guardrail S4, ADR 0030): funzioni pure, ai bordi."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import guardrail
from spesometro_core.guardrail import (
    BOZZE_APERTE_MASSIME,
    CARICAMENTI_ORA,
    DOMANDA_IN_CHAT,
    DOMANDE_GIORNO,
    DOMANDE_MINUTO,
    FINESTRA_CARICAMENTI,
    FUORI_QUOTA,
    LIMITI_DEFAULT,
    NUOVO_SCONTRINO,
    NUOVO_VOLANTINO,
    PREPARAZIONI_APERTE_MASSIME,
    QUOTA_DEMO_DOMANDE,
    QUOTA_DEMO_JOB,
    RIGHE_MASSIME_SCONTRINO,
    STIME_JOB_USD,
    TIPI_CARICAMENTO,
    TIPI_JOB_LLM,
    TIPI_JOB_QUOTA,
    Ammesso,
    Ammissione,
    Consumo,
    Limiti,
    Motivo,
    Richiesta,
    Rifiutato,
    allarme_da_ambiente,
    conferma_scontrino,
    conferma_volantino,
    giorno_italiano,
    limiti_da_ambiente,
    messaggio_rifiuto,
    stima_matching,
)

D = Decimal


def ammissione(
    consumo: Consumo, richiesta: Richiesta, *, demo: bool, limiti: Limiti = LIMITI_DEFAULT
) -> Ammissione:
    return guardrail.ammissione(consumo, richiesta, demo=demo, limiti=limiti)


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
    **altri: Any,
) -> Consumo:
    return Consumo(
        spesa_utente=D(spesa_utente),
        spesa_globale=D(spesa_globale),
        job_quota_oggi=job_quota_oggi,
        caricamenti_ultima_ora=caricamenti,
        primo_caricamento=primo_caricamento,
        domande_oggi=domande,
        **altri,
    )


def test_i_limiti_sono_quelli_della_spec() -> None:
    assert Limiti() == LIMITI_DEFAULT
    assert (LIMITI_DEFAULT.tetto_utente_usd, LIMITI_DEFAULT.allarme_globale_usd) == (D(1), D(5))
    assert (LIMITI_DEFAULT.pagine_giorno, LIMITI_DEFAULT.scontrini_giorno) == (180, 15)
    assert (DOMANDE_MINUTO, DOMANDE_GIORNO) == (6, 60)
    assert (BOZZE_APERTE_MASSIME, PREPARAZIONI_APERTE_MASSIME) == (10, 3)
    assert RIGHE_MASSIME_SCONTRINO == 150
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
    esito = ammissione(_consumo(spesa_utente="1.00"), FUORI_QUOTA, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE


def test_senza_consumo_si_e_ammessi() -> None:
    assert ammissione(_consumo(), CARICAMENTO, demo=False) == Ammesso()


# --- Tetti di spesa: valgono quando la spesa ha già raggiunto il tetto ------------------------


@pytest.mark.parametrize(("spesa", "ammesso"), [("0.9999", True), ("1.00", False), ("1.01", False)])
def test_tetto_utente_al_bordo(spesa: str, ammesso: bool) -> None:
    esito = ammissione(_consumo(spesa_utente=spesa, spesa_globale=spesa), RIPROVA, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert esito.motivo is Motivo.TETTO_UTENTE


@pytest.mark.parametrize(("spesa", "ammesso"), [("4.99", True), ("5.00", False)])
def test_allarme_globale_al_bordo(spesa: str, ammesso: bool) -> None:
    esito = ammissione(_consumo(spesa_globale=spesa), RIPROVA, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert esito.motivo is Motivo.ALLARME_GLOBALE


def test_l_allarme_globale_viene_prima_di_quello_dell_utente() -> None:
    esito = ammissione(_consumo(spesa_utente="1.00", spesa_globale="5.00"), RIPROVA, demo=False)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.ALLARME_GLOBALE


def test_il_rifiuto_per_spesa_porta_la_spesa() -> None:
    esito = ammissione(_consumo(spesa_utente="1.12", spesa_globale="1.60"), RIPROVA, demo=False)

    assert esito == Rifiutato(Motivo.TETTO_UTENTE, spesa=D("1.12"), job_richiesti=1, limite=D(1))


# --- Quota demo: Job di oggi + Job dell'azione > 30 -------------------------------------------


@pytest.mark.parametrize(
    ("oggi", "richiesti", "ammesso"),
    [(29, 1, True), (30, 1, False), (25, 5, True), (25, 6, False), (0, 31, False)],
)
def test_quota_demo_al_bordo(oggi: int, richiesti: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(job_quota_oggi=oggi), Richiesta(job_llm=richiesti), demo=True)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert esito == Rifiutato(Motivo.QUOTA_DEMO, spesa=D(0), job_richiesti=richiesti, limite=30)


def test_la_quota_demo_non_vale_per_gli_altri_utenti() -> None:
    assert ammissione(_consumo(job_quota_oggi=300), Richiesta(job_llm=40), demo=False) == Ammesso()


def test_la_demo_e_soggetta_anche_ai_tetti_di_spesa_prima_della_quota() -> None:
    esito = ammissione(_consumo(spesa_utente="1.00", job_quota_oggi=30), RIPROVA, demo=True)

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
            limite=10,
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
        assert esito == Rifiutato(Motivo.QUOTA_DEMO_DOMANDE, spesa=D(0), job_richiesti=0, limite=40)


def test_la_quota_delle_domande_della_demo_non_vale_per_gli_altri_utenti() -> None:
    assert ammissione(_consumo(domande=59), DOMANDA_IN_CHAT, demo=False) == Ammesso()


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
    [("1.00", "1.00", Motivo.TETTO_UTENTE), ("0.10", "5.00", Motivo.ALLARME_GLOBALE)],
)
def test_la_domanda_rispetta_i_tetti_di_spesa(
    spesa_utente: str, spesa_globale: str, motivo: Motivo
) -> None:
    consumo = _consumo(spesa_utente=spesa_utente, spesa_globale=spesa_globale)

    esito = ammissione(consumo, DOMANDA_IN_CHAT, demo=False)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is motivo


def test_per_la_demo_i_tetti_vengono_prima_della_quota_delle_domande() -> None:
    esito = ammissione(_consumo(spesa_utente="1.00", domande=40), DOMANDA_IN_CHAT, demo=True)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE


# --- Previsto della coda: entra nel tetto dell'utente, mai nell'allarme di tutti --------------


def test_il_previsto_della_coda_conta_nel_tetto_dell_utente() -> None:
    esito = ammissione(
        _consumo(spesa_utente="0.40", previsto_utente=D("0.60")), FUORI_QUOTA, demo=False
    )

    assert isinstance(esito, Rifiutato)
    assert (esito.motivo, esito.spesa) == (Motivo.TETTO_UTENTE, D("1.00"))


def test_l_allarme_globale_guarda_solo_il_pagato() -> None:
    consumo = _consumo(spesa_globale="4.99", previsto_utente=D("0.90"))

    assert ammissione(consumo, FUORI_QUOTA, demo=False) == Ammesso()


@pytest.mark.parametrize(("speso", "ammesso"), [("0.82", True), ("0.8201", False)])
def test_la_conferma_di_un_volantino_aggiunge_la_stima_delle_pagine(
    speso: str, ammesso: bool
) -> None:
    # 60 pagine a 0,003 $: 0,18 $.
    esito = ammissione(_consumo(spesa_utente=speso), conferma_volantino(60), demo=False)

    assert (esito == Ammesso()) is ammesso


def test_la_conferma_di_uno_scontrino_aggiunge_la_stima_del_matching() -> None:
    assert stima_matching(20) == D("0.015")
    assert conferma_scontrino(20) == Richiesta(job_llm=0, spesa_stimata=D("0.015"))


def test_ogni_tipo_che_chiama_un_modello_ha_la_sua_stima() -> None:
    assert set(STIME_JOB_USD) == TIPI_JOB_LLM
    assert STIME_JOB_USD["estrazione_pagina_volantino"] == D("0.003")


# --- Quote degli utenti: pagine, scontrini e domande al giorno --------------------------------


@pytest.mark.parametrize(
    ("oggi", "pagine", "ammesso", "rimaste"),
    [(120, 60, True, 0), (121, 60, False, 59), (180, 1, False, 0), (190, 1, False, 0)],
)
def test_quota_delle_pagine_al_bordo(oggi: int, pagine: int, ammesso: bool, rimaste: int) -> None:
    esito = ammissione(_consumo(pagine_oggi=oggi), conferma_volantino(pagine), demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert (esito.motivo, esito.limite, esito.rimasti) == (Motivo.QUOTA_PAGINE, 180, rimaste)


@pytest.mark.parametrize(("oggi", "ammesso"), [(14, True), (15, False), (16, False)])
def test_quota_degli_scontrini_al_bordo(oggi: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(scontrini_oggi=oggi), NUOVO_SCONTRINO, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert (esito.motivo, esito.limite) == (Motivo.QUOTA_SCONTRINI, 15)


@pytest.mark.parametrize(("oggi", "ammesso"), [(59, True), (60, False)])
def test_quota_delle_domande_al_bordo(oggi: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(domande=oggi), DOMANDA_IN_CHAT, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert (esito.motivo, esito.limite) == (Motivo.QUOTA_DOMANDE, 60)


def test_la_quota_degli_scontrini_non_ferma_un_volantino_ne_una_conferma() -> None:
    consumo = _consumo(scontrini_oggi=15, bozze_aperte=10)

    assert ammissione(consumo, NUOVO_VOLANTINO, demo=False) == Ammesso()
    assert ammissione(consumo, conferma_scontrino(10), demo=False) == Ammesso()


# --- Bozze e preparazioni aperte ----------------------------------------------------------------


@pytest.mark.parametrize(("aperte", "ammesso"), [(9, True), (10, False)])
def test_bozze_aperte_al_bordo(aperte: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(bozze_aperte=aperte), NUOVO_SCONTRINO, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert esito.motivo is Motivo.BOZZE_APERTE


@pytest.mark.parametrize(("aperte", "ammesso"), [(2, True), (3, False)])
def test_preparazioni_aperte_al_bordo(aperte: int, ammesso: bool) -> None:
    esito = ammissione(_consumo(preparazioni_aperte=aperte), NUOVO_VOLANTINO, demo=False)

    assert (esito == Ammesso()) is ammesso
    if not ammesso:
        assert isinstance(esito, Rifiutato)
        assert esito.motivo is Motivo.PREPARAZIONI_APERTE


@pytest.mark.parametrize("richiesta", [NUOVO_SCONTRINO, NUOVO_VOLANTINO])
def test_la_demo_ha_la_sua_quota_e_nessun_limite_sulle_bozze_aperte(richiesta: Richiesta) -> None:
    consumo = _consumo(scontrini_oggi=20, pagine_oggi=200, bozze_aperte=12, preparazioni_aperte=5)

    assert ammissione(consumo, richiesta, demo=True) == Ammesso()


def test_ordine_dei_controlli() -> None:
    """Togliendo ogni volta il limite che ha fermato l'azione, si ferma al successivo."""
    pieno = _consumo(
        spesa_utente="1",
        spesa_globale="5",
        caricamenti=10,
        scontrini_oggi=15,
        bozze_aperte=10,
    )
    motivi = []
    for libera in (
        {"spesa_globale": D(1)},
        {"spesa_utente": D(0)},
        {"scontrini_oggi": 0},
        {"bozze_aperte": 0},
        {"caricamenti_ultima_ora": 0},
    ):
        esito = ammissione(pieno, NUOVO_SCONTRINO, demo=False)
        assert isinstance(esito, Rifiutato)
        motivi.append(esito.motivo)
        pieno = replace(pieno, **libera)

    assert motivi == [
        Motivo.ALLARME_GLOBALE,
        Motivo.TETTO_UTENTE,
        Motivo.QUOTA_SCONTRINI,
        Motivo.BOZZE_APERTE,
        Motivo.CARICAMENTI,
    ]
    assert ammissione(pieno, NUOVO_SCONTRINO, demo=False) == Ammesso()


# --- Limiti dalle variabili d'ambiente ----------------------------------------------------------


def test_senza_variabili_valgono_i_default() -> None:
    assert limiti_da_ambiente({}) == LIMITI_DEFAULT
    assert limiti_da_ambiente({"TETTO_UTENTE_USD": " "}) == LIMITI_DEFAULT


def test_i_limiti_si_leggono_dalle_variabili() -> None:
    limiti = limiti_da_ambiente(
        {
            "TETTO_UTENTE_USD": "0.75",
            "ALLARME_GLOBALE_USD": "8",
            "QUOTA_PAGINE_GIORNO": "90",
            "QUOTA_SCONTRINI_GIORNO": "4",
            "QUOTA_PAGINE_CATALOGO": "240",
        }
    )

    assert limiti == Limiti(D("0.75"), D(8), 90, 4, 240)
    esito = ammissione(_consumo(spesa_utente="0.75"), FUORI_QUOTA, demo=False, limiti=limiti)
    assert isinstance(esito, Rifiutato)
    assert messaggio_rifiuto(esito) == (
        "Hai raggiunto il limite di spesa di oggi (0,75 $). Riprova domani."
    )


@pytest.mark.parametrize(
    "variabile",
    [
        "TETTO_UTENTE_USD",
        "ALLARME_GLOBALE_USD",
        "QUOTA_PAGINE_GIORNO",
        "QUOTA_SCONTRINI_GIORNO",
        "QUOTA_PAGINE_CATALOGO",
    ],
)
@pytest.mark.parametrize("valore", ["0", "-1", "dieci", "NaN", "Infinity", "1,5"])
def test_un_valore_non_valido_e_un_errore_che_nomina_la_variabile(
    variabile: str, valore: str
) -> None:
    with pytest.raises(ValueError, match=variabile):
        limiti_da_ambiente({variabile: valore})


def test_il_tetto_dell_utente_non_supera_l_allarme() -> None:
    with pytest.raises(ValueError, match="TETTO_UTENTE_USD"):
        limiti_da_ambiente({"TETTO_UTENTE_USD": "6"})
    with pytest.raises(ValueError):
        Limiti(tetto_utente_usd=D(6))


def test_la_sentinella_legge_il_solo_allarme() -> None:
    assert allarme_da_ambiente({"ALLARME_GLOBALE_USD": "0.5"}) == D("0.5")


# --- Messaggi ---------------------------------------------------------------------------------


def test_messaggio_dell_allarme_globale() -> None:
    rifiuto = Rifiutato(Motivo.ALLARME_GLOBALE, spesa=D("5.10"), job_richiesti=1, limite=D(5))

    assert messaggio_rifiuto(rifiuto) == (
        "Spesometro ha raggiunto il limite di spesa di oggi per tutti. Riprova domani."
    )


def test_messaggio_del_tetto_utente() -> None:
    rifiuto = Rifiutato(Motivo.TETTO_UTENTE, spesa=D("1.51"), job_richiesti=1, limite=D("1.5"))

    assert messaggio_rifiuto(rifiuto) == (
        "Hai raggiunto il limite di spesa di oggi (1,50 $). Riprova domani."
    )


@pytest.mark.parametrize(
    ("pagato", "previsto", "pagine", "per_la_coda"),
    [
        ("0.40", "0.60", 0, True),
        ("0.90", "0.05", 20, True),  # senza la coda le 20 pagine (0,06 $) ci starebbero
        ("0.95", "0.01", 20, False),  # le 20 pagine non ci stanno comunque
        ("1.00", "0.60", 0, False),
    ],
)
def test_il_tetto_raggiunto_dalla_coda_chiede_di_aspettare_non_di_tornare_domani(
    pagato: str, previsto: str, pagine: int, per_la_coda: bool
) -> None:
    consumo = _consumo(spesa_utente=pagato, previsto_utente=D(previsto))
    esito = ammissione(consumo, conferma_volantino(pagine), demo=False)

    assert isinstance(esito, Rifiutato)
    assert esito.motivo is Motivo.TETTO_UTENTE
    assert messaggio_rifiuto(esito) == (
        "Coi lavori che hai in coda arrivi al limite di spesa di oggi (1,00 $). "
        "Aspetta che finiscano e riprova."
        if per_la_coda
        else "Hai raggiunto il limite di spesa di oggi (1,00 $). Riprova domani."
    )


def test_messaggio_della_quota_demo_con_i_lavori_chiesti() -> None:
    rifiuto = Rifiutato(Motivo.QUOTA_DEMO, spesa=D(0), job_richiesti=12, limite=30)

    assert messaggio_rifiuto(rifiuto) == (
        "L'account demo ha usato i 30 lavori di oggi (questo ne chiede 12). Riprova domani."
    )


def test_messaggio_della_quota_delle_domande() -> None:
    rifiuto = Rifiutato(Motivo.QUOTA_DEMO_DOMANDE, spesa=D(0), job_richiesti=0, limite=40)

    assert messaggio_rifiuto(rifiuto) == (
        "L'account demo ha fatto le 40 domande di oggi. Riprova domani."
    )


@pytest.mark.parametrize(
    ("motivo", "limite", "rimasti", "atteso"),
    [
        (
            Motivo.QUOTA_PAGINE,
            180,
            12,
            "Oggi puoi ancora leggere 12 pagine di volantino (questo ne ha 40). "
            "Riprova domani o carica meno pagine.",
        ),
        (
            Motivo.QUOTA_PAGINE,
            180,
            1,
            "Oggi puoi ancora leggere 1 pagina di volantino (questo ne ha 40). "
            "Riprova domani o carica meno pagine.",
        ),
        (Motivo.QUOTA_SCONTRINI, 15, 0, "Hai caricato i 15 scontrini di oggi. Riprova domani."),
        (Motivo.QUOTA_DOMANDE, 60, 0, "Hai fatto le 60 domande di oggi. Riprova domani."),
        (
            Motivo.BOZZE_APERTE,
            10,
            0,
            "Hai già 10 scontrini da confermare: conferma o scarta quelli prima di caricarne "
            "altri.",
        ),
        (
            Motivo.PREPARAZIONI_APERTE,
            3,
            0,
            "Hai già 3 volantini da confermare: conferma o scarta quelli prima di caricarne altri.",
        ),
    ],
)
def test_messaggi_delle_quote_e_degli_aperti(
    motivo: Motivo, limite: int, rimasti: int, atteso: str
) -> None:
    rifiuto = Rifiutato(motivo, spesa=D(0), job_richiesti=40, limite=limite, rimasti=rimasti)

    assert messaggio_rifiuto(rifiuto) == atteso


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
    rifiuto = Rifiutato(
        Motivo.CARICAMENTI, spesa=D(0), job_richiesti=1, limite=10, riprova_alle=riprova_alle
    )

    assert messaggio_rifiuto(rifiuto) == (
        f"Hai caricato 10 file nell'ultima ora. Puoi riprovare alle {orario}."
    )


def test_senza_orario_i_caricamenti_dicono_riprova_piu_tardi() -> None:
    rifiuto = Rifiutato(Motivo.CARICAMENTI, spesa=D(0), job_richiesti=1, limite=10)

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


@pytest.mark.parametrize("richiesta", [NUOVO_SCONTRINO, DOMANDA_IN_CHAT, FUORI_QUOTA])
def test_un_conto_non_attivo_non_accoda_nulla(richiesta: Richiesta) -> None:
    esito = ammissione(_consumo(conto_attivo=False), richiesta, demo=False)
    assert isinstance(esito, Rifiutato)
    assert (esito.motivo, esito.per_spesa) == (Motivo.CONTO_NON_ATTIVO, False)
    assert messaggio_rifiuto(esito) == "La tua sessione non è più valida: accedi di nuovo."
