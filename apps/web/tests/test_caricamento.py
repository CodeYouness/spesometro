"""Caricamento senza database (in CI): parti pure del `Job` accodato, login e link dalla home.

Il flusso con il database è in `integration/test_caricamento.py`.
"""

import uuid

import pytest
from nicegui.testing import User
from spesometro_web.salvataggio.caricamento import impronta, payload_job, percorso_oggetto

USER_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")
JOB_ID = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
# sha256("abc"), vettore di prova di FIPS 180-2.
SHA256_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_l_impronta_e_lo_sha256_esadecimale_dei_byte() -> None:
    assert impronta(b"abc") == SHA256_ABC


def test_byte_diversi_hanno_impronte_diverse() -> None:
    assert impronta(b"abc") != impronta(b"abd")


def test_il_percorso_dell_oggetto_e_utente_barra_job() -> None:
    assert percorso_oggetto(USER_ID, JOB_ID) == (
        "11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    )


def test_il_payload_porta_impronta_e_percorso() -> None:
    assert payload_job(b"abc", USER_ID, JOB_ID) == {
        "impronta": SHA256_ABC,
        "percorso": "11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    }


@pytest.mark.parametrize(
    "percorso", ["/scontrini/carica", "/scontrini/job/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"]
)
async def test_senza_sessione_caricamento_e_job_rimandano_al_login(
    user: User, percorso: str
) -> None:
    await user.open(percorso)

    await user.should_see(marker="accedi")


async def test_dalla_home_si_arriva_al_caricamento(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")

    user.find(marker="link-caricamento").click()

    await user.should_see(marker="caricamento")
