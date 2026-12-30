"""Le regole della sentinella senza database né rete (ADR 0040)."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_db import sentinella
from spesometro_db.sentinella import (
    Guasto,
    da_avvisare,
    guasti_dello_spazio,
    guasto_del_backup,
    guasto_del_sito,
    main,
    tipo_errore,
)

ADESSO = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
FALLITO = Guasto("fallito:matching_scontrino:APITimeoutError:2026-12-18", "Lavori falliti: 1")


@pytest.mark.parametrize(
    ("errore", "atteso"),
    [
        ("APITimeoutError", "APITimeoutError"),
        ("OutputNonValido: righe.3.descrizione LATTE", "OutputNonValido"),
        ("lease scaduto: tentativi esauriti", "lease scaduto"),
        ("LATTE UHT 1,29", "altro errore"),
        (None, "altro errore"),
    ],
)
def test_dell_errore_esce_solo_il_tipo(errore, atteso):
    assert tipo_errore(errore) == atteso


def test_un_guasto_avvisa_una_volta_e_di_nuovo_se_torna():
    nuovi, stato = da_avvisare([FALLITO], set())
    assert nuovi == [FALLITO]
    nuovi, stato = da_avvisare([FALLITO], stato)
    assert nuovi == []
    _, stato = da_avvisare([], stato)
    assert stato == set()
    assert da_avvisare([FALLITO], stato)[0] == [FALLITO]


def test_la_spesa_di_un_giorno_avvisa_una_volta_anche_se_poi_arriva_all_allarme():
    vicina, raggiunto = Guasto("spesa:2026-12-25", "80%"), Guasto("allarme:2026-12-25", "100%")
    nuovi, stato = da_avvisare([vicina], set())
    assert nuovi == [vicina]
    nuovi, stato = da_avvisare([raggiunto], stato)
    assert (nuovi, stato) == ([], {raggiunto.chiave})
    assert da_avvisare([vicina], stato)[0] == []  # allarme alzato nella giornata
    domani = Guasto("allarme:2026-12-26", "100%")
    assert da_avvisare([domani], stato)[0] == [domani]
    assert da_avvisare([raggiunto], set())[0] == [raggiunto]


def test_col_database_giu_i_guasti_gia_avvisati_restano():
    giu = Guasto("database", "Database non leggibile")
    nuovi, stato = da_avvisare([giu], {FALLITO.chiave, "sito"}, database_letto=False)
    assert nuovi == [giu]
    assert stato == {"database", FALLITO.chiave}


def test_il_sito_e_giu_solo_dopo_quattro_prove():
    pause: list[float] = []
    risposte = iter([503, TimeoutError(), 502, 200])

    def leggi(url):
        esito = next(risposte)
        if isinstance(esito, Exception):
            raise esito
        return esito

    assert guasto_del_sito("u", leggi=leggi, dormi=pause.append) is None
    assert len(pause) == 3
    guasto = guasto_del_sito("u", leggi=lambda _: 503, dormi=pause.append)
    assert guasto is not None and "HTTP 503" in guasto.testo


def test_backup_vecchio_o_mai_riuscito():
    assert guasto_del_backup(ADESSO - timedelta(days=7), adesso=ADESSO) is None
    assert guasto_del_backup(ADESSO - timedelta(days=9), adesso=ADESSO) is not None
    assert guasto_del_backup(None, adesso=ADESSO) is not None


@pytest.fixture
def giro(monkeypatch, tmp_path):
    """Un giro completo con un `Job` fallito e senza rete; `avvia_claude` si sostituisce."""

    async def database(adesso, allarme):
        return [FALLITO], Decimal("0.31"), 42

    monkeypatch.setenv("HEALTH_URL", "u")
    monkeypatch.setenv("GITHUB_REPOSITORY", "r")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr(sentinella, "_status", lambda url: 200)
    monkeypatch.setattr(sentinella, "_leggi_database", database)
    monkeypatch.setattr(sentinella, "_ultimo_backup", lambda repo, token: datetime.now(UTC))
    return tmp_path / "stato.json"


def test_avvisa_salva_lo_stato_e_non_ripete(giro, monkeypatch):
    avvisi: list[str] = []
    monkeypatch.setattr(sentinella, "avvia_claude", avvisi.append)
    assert main(["--stato", str(giro)]) == 0
    assert main(["--stato", str(giro)]) == 0
    assert len(avvisi) == 1
    assert json.loads(giro.read_text()) == [FALLITO.chiave]


def test_se_l_avviso_non_parte_lo_stato_non_si_salva(giro, monkeypatch):
    monkeypatch.delenv("CLAUDE_FIRE_URL", raising=False)
    assert main(["--stato", str(giro)]) == 1  # secret mancante: il run fallisce, mai in silenzio
    assert not giro.exists()

    def rotta(testo):
        raise TimeoutError

    monkeypatch.setattr(sentinella, "avvia_claude", rotta)
    assert main(["--stato", str(giro)]) == 1
    assert not giro.exists()


def test_lo_spazio_avvisa_a_ogni_gradino_una_volta():
    assert guasti_dello_spazio(349) == []
    primo = guasti_dello_spazio(350)
    assert [g.chiave for g in primo] == ["spazio:350"]
    nuovi, stato = da_avvisare(primo, set())
    assert nuovi == primo
    assert da_avvisare(guasti_dello_spazio(360), stato)[0] == []  # già avvisato
    nuovi, stato = da_avvisare(guasti_dello_spazio(430), stato)
    assert [g.chiave for g in nuovi] == ["spazio:425"]
    assert [g.chiave for g in guasti_dello_spazio(480)][-1] == "spazio:475"
    assert "480 MB" in guasti_dello_spazio(480)[0].testo


def test_lo_spazio_si_legge_nel_log_a_ogni_giro(giro, monkeypatch, capsys):
    monkeypatch.setattr(sentinella, "avvia_claude", lambda testo: None)
    assert main(["--stato", str(giro)]) == 0
    assert "Spazio del database: 42 MB su 500" in capsys.readouterr().out


def test_un_allarme_non_valido_ferma_il_comando(giro, monkeypatch, capsys):
    monkeypatch.setenv("ALLARME_GLOBALE_USD", "tanto")
    assert main(["--stato", str(giro)]) == 1
    assert not giro.exists()
    assert "ValueError" in capsys.readouterr().err


def test_il_database_illeggibile_non_porta_il_messaggio(giro, monkeypatch, capsys):
    async def rotto(adesso, allarme):
        raise RuntimeError("postgresql://utente:segreto@host")

    avvisi: list[str] = []
    monkeypatch.setattr(sentinella, "_leggi_database", rotto)
    monkeypatch.setattr(sentinella, "avvia_claude", avvisi.append)
    assert main(["--stato", str(giro)]) == 0
    assert "RuntimeError" in avvisi[0]
    assert "segreto" not in avvisi[0] + "".join(capsys.readouterr())


def test_github_illeggibile_non_ferma_gli_altri_avvisi(giro, monkeypatch):
    def rotta(repo, token):
        raise TimeoutError

    avvisi: list[str] = []
    giro.write_text(json.dumps(["backup"]))
    monkeypatch.setattr(sentinella, "_ultimo_backup", rotta)
    monkeypatch.setattr(sentinella, "avvia_claude", avvisi.append)
    assert main(["--stato", str(giro)]) == 0
    assert len(avvisi) == 1
    assert json.loads(giro.read_text()) == ["backup", FALLITO.chiave]
