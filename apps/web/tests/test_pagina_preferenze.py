"""Pagina `/preferenze` senza Docker (ticket 07 di lista-ottimizzata): login, database giù e
validazione.

L'engine di `nicegui_main.py` non si connette mai; il database si simula sostituendo per nome
le funzioni di `spesometro_db` che la pagina usa (dopo ogni test NiceGUI toglie da
`sys.modules` i moduli delle pagine: quello importato qui non sarebbe quello della pagina).
"""

from typing import Any

import pytest
from nicegui.testing import User
from spesometro_db.lista import Preferenze
from sqlalchemy.exc import OperationalError

PERCORSO = "/preferenze"
MODULO = "spesometro_web.preferenze.pagina"
ERRORE_DEL_POOLER = OperationalError("SELECT app_user", {}, OSError("LATTE PS UHT 1L"))


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _database_giu(*args: Any, **kwargs: Any) -> None:
    raise ERRORE_DEL_POOLER


@pytest.fixture
def database_finto(monkeypatch: pytest.MonkeyPatch) -> list[Preferenze]:
    """Lettura riuscita coi default e niente scontrini; il salvataggio fallisce come col pooler
    giù. Restituisce le preferenze passate al salvataggio."""
    salvate: list[Preferenze] = []

    async def leggi(*args: Any, **kwargs: Any) -> Preferenze:
        return Preferenze()

    async def giorni(*args: Any, **kwargs: Any) -> list[object]:
        return []

    async def salva(*args: Any, preferenze: Preferenze, **kwargs: Any) -> None:
        salvate.append(preferenze)
        raise ERRORE_DEL_POOLER

    monkeypatch.setattr(f"{MODULO}.leggi_preferenze", leggi)
    monkeypatch.setattr(f"{MODULO}.giorni_di_spesa", giorni)
    monkeypatch.setattr(f"{MODULO}.salva_preferenze", salva)
    return salvate


def _campo(user: User, marker: str) -> Any:
    (campo,) = user.find(marker=marker).elements
    return campo


async def test_senza_sessione_la_pagina_rimanda_al_login(user: User) -> None:
    await user.open(PERCORSO)

    await user.should_see(marker="accedi")
    await user.should_not_see(marker="preferenze")


async def test_col_database_giu_la_pagina_dice_di_riprovare_senza_errore(
    user: User, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await _entra(user)
    monkeypatch.setattr(f"{MODULO}.leggi_preferenze", _database_giu)

    await user.open(PERCORSO)

    await user.should_see(marker="preferenze-non-disponibile")
    await user.should_see("riprova tra poco")
    await user.should_see(marker="link-home")
    await user.should_not_see(marker="preferenze")
    await user.should_not_see(marker="esclusioni")
    assert "OperationalError" in caplog.text
    assert "LATTE" not in caplog.text


async def test_la_lista_porta_alle_preferenze(user: User, database_finto: list[Preferenze]) -> None:
    await _entra(user)
    await user.open("/lista")

    user.find(marker="link-preferenze").click()

    await user.should_see(marker="preferenze")
    await user.should_see("Nessuno scontrino ancora")
    await user.should_see(marker="nessuna-esclusione")


async def test_col_database_giu_al_salvataggio_un_avviso(
    user: User, database_finto: list[Preferenze]
) -> None:
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="salva").click()

    await user.should_see("Preferenze non salvate")
    await user.should_not_see("Preferenze salvate")
    assert database_finto == [Preferenze()]  # i default ripassano invariati


async def test_valori_sbagliati_non_arrivano_al_database(
    user: User, database_finto: list[Preferenze]
) -> None:
    await _entra(user)
    await user.open(PERCORSO)
    _campo(user, "soglia").value = "-3"
    _campo(user, "sconto-minimo").value = "150"

    user.find(marker="salva").click()

    await user.should_see("Soglia di viaggio: un importo")
    await user.should_see("una percentuale intera tra 1 e 99")
    assert len(user.find(marker="errore").elements) == 2
    assert database_finto == []
