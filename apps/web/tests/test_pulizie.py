"""Regole delle pulizie, senza database: scadenza, originali da eliminare, cadenza (ticket 15)."""

from datetime import UTC, datetime, timedelta

import pytest
from spesometro_web.salvataggio.pulizie import (
    bozza_scaduta,
    originale_da_eliminare,
    tocca_alla_pulizia,
)

ADESSO = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def test_una_bozza_da_confermare_di_7_giorni_e_un_minuto_e_scaduta() -> None:
    creato_il = ADESSO - timedelta(days=7, minutes=1)

    assert bozza_scaduta(creato_il=creato_il, esito="da_confermare", adesso=ADESSO) is True


def test_una_bozza_da_confermare_di_6_giorni_non_e_scaduta() -> None:
    creato_il = ADESSO - timedelta(days=6)

    assert bozza_scaduta(creato_il=creato_il, esito="da_confermare", adesso=ADESSO) is False


@pytest.mark.parametrize("esito", ["confermata", "scartata", "duplicata", "scaduta", None])
def test_scade_solo_una_bozza_da_confermare(esito: str | None) -> None:
    creato_il = ADESSO - timedelta(days=30)

    assert bozza_scaduta(creato_il=creato_il, esito=esito, adesso=ADESSO) is False


@pytest.mark.parametrize(
    ("stato", "esito"),
    [
        ("done", "confermata"),
        ("done", "scartata"),
        ("done", "duplicata"),
        ("done", "scaduta"),
        ("failed", None),
        # Un fallimento dopo un'estrazione pagata può avere un `risultato` con il costo.
        ("failed", "da_confermare"),
    ],
)
def test_l_originale_di_un_job_chiuso_si_elimina(stato: str, esito: str | None) -> None:
    assert originale_da_eliminare(stato=stato, esito=esito) is True


@pytest.mark.parametrize(
    ("stato", "esito"),
    [
        ("pending", None),
        ("running", None),
        ("done", "da_confermare"),
        # Esito mancante o sconosciuto: nel dubbio l'originale resta.
        ("done", None),
        ("done", "inatteso"),
    ],
)
def test_l_originale_di_una_bozza_aperta_resta(stato: str, esito: str | None) -> None:
    assert originale_da_eliminare(stato=stato, esito=esito) is False


def test_la_prima_passata_e_all_avvio() -> None:
    assert tocca_alla_pulizia(ultima=None, adesso=ADESSO) is True


def test_dopo_una_passata_la_prossima_tocca_dopo_un_ora() -> None:
    assert tocca_alla_pulizia(ultima=ADESSO, adesso=ADESSO) is False
    assert tocca_alla_pulizia(ultima=ADESSO, adesso=ADESSO + timedelta(minutes=59)) is False
    assert tocca_alla_pulizia(ultima=ADESSO, adesso=ADESSO + timedelta(hours=1)) is True
    assert tocca_alla_pulizia(ultima=ADESSO, adesso=ADESSO + timedelta(hours=5)) is True
