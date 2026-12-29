"""Testi di «I tuoi scontrini», conferma rapida e riepilogo: funzioni pure (S6-2)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Scontrino
from spesometro_db.scontrini import RiepilogoScontrino
from spesometro_web.salvataggio import pagina_riepilogo as riepilogo
from spesometro_web.salvataggio import testi_elenco, vista_bozza
from spesometro_web.salvataggio.letture import LavoroInElenco
from spesometro_web.salvataggio.vista_bozza import bozza_in_modifica, conferma_rapida

CREATO = datetime(2026, 11, 18, 17, 0, tzinfo=UTC)  # le 18 in Italia; scade il 25 alle 18


def _scontrino(**campi: Any) -> Scontrino:
    riga = {"testo_grezzo": "PANE", "quantita": "1", "prezzo": "2.00", "sconto": "0"}
    base = {
        "catena": "lidl",
        "data": "2026-11-18",
        "ora": "18:42",
        "totale": "2.00",
        "righe": [riga],
        "sconti_scontrino": [],
    }
    return Scontrino.model_validate(base | campi)


@pytest.mark.parametrize(
    ("campi", "rapida"),
    [
        ({}, True),
        ({"data": None}, False),
        ({"ora": None}, False),
        ({"totale": "2.01"}, False),
        ({"righe": [], "totale": "0.00"}, False),
    ],
)
def test_conferma_rapida_solo_se_torna_e_non_manca_niente(
    campi: dict[str, Any], rapida: bool
) -> None:
    assert conferma_rapida(_scontrino(**campi)) is rapida


def test_i_mancanti_si_dicono_insieme() -> None:
    data, ora = "Manca la data: scrivila com'è sullo scontrino.", "Manca l'ora."
    assert (
        vista_bozza.testo_mancanti(bozza_in_modifica(_scontrino(data=None, ora=None)))
        == f"{data} {ora}"
    )
    assert vista_bozza.testo_mancanti(bozza_in_modifica(_scontrino(ora=None))) == ora
    non_torna = bozza_in_modifica(_scontrino(totale="3.00"))
    assert vista_bozza.testo_mancanti(non_torna) == vista_bozza.TESTO_NON_TORNA
    assert vista_bozza.testo_mancanti(bozza_in_modifica(_scontrino())) == ""


@pytest.mark.parametrize(
    ("adesso", "testo"),
    [
        (CREATO, "scade tra 7 giorni"),
        (datetime(2026, 11, 23, 12, tzinfo=UTC), "scade tra 2 giorni"),
        # Mancano trenta ore, ma è domani.
        (datetime(2026, 11, 24, 11, tzinfo=UTC), "scade domani"),
        # In Italia è già il 25: a contare i giorni in UTC sarebbe «domani».
        (datetime(2026, 11, 24, 23, 30, tzinfo=UTC), "scade oggi"),
        (datetime(2026, 11, 25, 16, 59, tzinfo=UTC), "scade oggi"),
    ],
)
def test_scadenza_sul_calendario_italiano(adesso: datetime, testo: str) -> None:
    assert testi_elenco.testo_scadenza(CREATO, adesso) == testo


@pytest.mark.parametrize(
    ("stato", "esito", "passati", "testo"),
    [
        ("pending", None, 0, "In lettura…"),
        ("running", None, 0, "In lettura…"),
        ("failed", None, 0, "Non letto: riprova con un'altra foto."),
        ("done", "scaduta", 8, "Scaduto: non confermato in 7 giorni."),
        ("done", "da_confermare", 5, "Da confermare · scade tra 2 giorni"),
        # Scaduta, ma la pulizia non è ancora passata.
        ("done", "da_confermare", 8, "Scaduto: non confermato in 7 giorni."),
    ],
)
def test_stato_di_un_lavoro(stato: str, esito: str | None, passati: int, testo: str) -> None:
    lavoro = LavoroInElenco(uuid.uuid4(), stato, esito, CREATO)
    assert testi_elenco.testo_stato(lavoro, CREATO + timedelta(days=passati)) == testo


def _riepilogo(prodotti: int = 2) -> RiepilogoScontrino:
    return RiepilogoScontrino(
        catena="lidl",
        data_ora=datetime(2026, 12, 28, 18, 42),
        totale=Decimal("41.80"),
        prodotti=prodotti,
        da_riconoscere=0,
        gruppi=(),
        primo=False,
    )


def test_la_riga_dello_scontrino_salvato() -> None:
    assert (
        riepilogo.testo_scontrino_salvato(_riepilogo())
        == "Lidl · 28/12/2026, 18:42 · 2 prodotti · 41,80 €"
    )
    assert "· 1 prodotto ·" in riepilogo.testo_scontrino_salvato(_riepilogo(1))


def test_senza_offerte_o_con_le_offerte_illeggibili() -> None:
    assert riepilogo.testo_in_offerta(_riepilogo(), []) == riepilogo.TESTO_NESSUNA_OFFERTA
    assert riepilogo.testo_in_offerta(_riepilogo(), None) == riepilogo.TESTO_OFFERTE_NON_LETTE
