"""Pagine con un id (rifiniture 09): id non valido → 404 in italiano nella cornice; database giù
alla prima lettura → «riprova tra poco», non un errore."""

import uuid
from typing import Any

import pytest
from nicegui.testing import User
from sqlalchemy.exc import OperationalError

PAGINE = [
    ("/scontrini/job/", "spesometro_web.salvataggio.pagina_job.job_di_estrazione"),
    ("/volantini/", "spesometro_web.volantini.pagina_volantino.volantino_letto"),
    (
        "/volantini/preparazione/",
        "spesometro_web.volantini.pagina_preparazione.preparazione_letta",
    ),
]


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


@pytest.mark.parametrize(("prefisso", "lettura"), PAGINE)
async def test_un_id_non_valido_e_una_pagina_non_trovata_nella_cornice(
    user: User, prefisso: str, lettura: str
) -> None:
    await _entra(user)

    risposta = await user.http_client.get(f"{prefisso}non-un-id")

    assert risposta.status_code == 404
    assert "Pagina non trovata" in risposta.text
    assert "SPESOMETRO" in risposta.text  # la cornice


@pytest.mark.parametrize("errore", [OperationalError("SELECT", {}, OSError()), OSError("giù")])
@pytest.mark.parametrize(("prefisso", "lettura"), PAGINE)
async def test_col_database_giu_la_pagina_dice_di_riprovare(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    prefisso: str,
    lettura: str,
    errore: Exception,
) -> None:
    await _entra(user)

    async def database_giu(*args: Any, **kwargs: Any) -> None:
        raise errore

    monkeypatch.setattr(lettura, database_giu)

    await user.open(f"{prefisso}{uuid.uuid4()}")

    await user.should_see(marker="pagina-non-disponibile")
    await user.should_see("riprova tra poco")
