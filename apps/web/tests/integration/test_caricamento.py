"""Tracer del salvataggio scontrino: caricare la foto e vederla in coda (ticket 04).

Utente di test di NiceGUI, Postgres usa e getta, Storage finto. Si guarda ciò che vede
l'utente, ciò che c'è nello Storage e ciò che c'è nel database dopo il caricamento.
"""

import hashlib
import uuid
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_db import accoda, crea_profilo
from spesometro_web.storage import StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
type Fabbrica = async_sessionmaker[AsyncSession]

SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
PREFISSO_JOB = "/scontrini/job/"
ATTESA = 20  # tentativi da 0,1 s: caricamento e letture passano dal database


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _carica(user: User, nome: str) -> tuple[bytes, uuid.UUID]:
    """Carica un file sintetico e restituisce i suoi byte e l'id del `Job` della pagina d'arrivo."""
    contenuto = (SINTETICI / nome).read_bytes()
    await user.open("/scontrini/carica")
    caricamento = user.find(marker="caricamento").elements.pop()
    assert isinstance(caricamento, ui.upload)
    await caricamento.handle_uploads([ui.upload.SmallFileUpload(nome, "image/png", contenuto)])
    await user.should_see(marker="stato-job", retries=ATTESA)
    percorso = user.back_history[-1]
    assert percorso.startswith(PREFISSO_JOB)
    return contenuto, uuid.UUID(percorso.removeprefix(PREFISSO_JOB))


async def _job(fabbrica: Fabbrica) -> list[RowMapping]:
    async with fabbrica() as session:
        risultato = await session.execute(text("SELECT id, user_id, tipo, stato, payload FROM job"))
        return list(risultato.mappings())


async def test_caricato_lo_scontrino_la_pagina_del_job_dice_che_l_estrazione_e_in_attesa(
    user: User,
) -> None:
    await _entra(user)

    await _carica(user, "semplice.png")

    await user.should_see("Estrazione in attesa")


@pytest.mark.parametrize("nome", ["semplice.png", "lungo.png"])
async def test_nello_storage_c_e_solo_l_originale_non_ridotto_in_utente_barra_job(
    user: User, storage: StorageFinto, nome: str
) -> None:
    await _entra(user)

    contenuto, job_id = await _carica(user, nome)

    assert storage.oggetti == {f"{UID}/{job_id}": contenuto}


async def test_nel_database_c_e_un_job_pending_di_estrazione_con_impronta_e_percorso(
    user: User, fabbrica: Fabbrica
) -> None:
    await _entra(user)

    contenuto, job_id = await _carica(user, "semplice.png")

    assert [dict(r) for r in await _job(fabbrica)] == [
        {
            "id": job_id,
            "user_id": UID,
            "tipo": "estrazione_scontrino",
            "stato": "pending",
            "payload": {
                "impronta": hashlib.sha256(contenuto).hexdigest(),
                "percorso": f"{UID}/{job_id}",
            },
        }
    ]


async def test_nessun_url_del_bucket_nell_html_delle_pagine(user: User) -> None:
    await _entra(user)
    _, job_id = await _carica(user, "semplice.png")

    for percorso in ("/scontrini/carica", f"{PREFISSO_JOB}{job_id}"):
        html = (await user.http_client.get(percorso)).text
        assert "storage/v1" not in html
        assert "receipts" not in html
        assert f"{UID}/{job_id}" not in html


async def test_il_job_di_un_altro_utente_e_un_id_inesistente_sono_pagine_che_non_esistono(
    user: User, fabbrica: Fabbrica
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    job_altrui = await accoda(
        fabbrica, user_id=altro, tipo="estrazione_scontrino", payload={"impronta": "x"}
    )
    await _entra(user)
    inesistente = await user.http_client.get("/questa-pagina-non-esiste")

    for percorso in (
        f"{PREFISSO_JOB}{job_altrui}",
        f"{PREFISSO_JOB}{uuid.uuid4()}",
        f"{PREFISSO_JOB}non-un-id",
    ):
        risposta = await user.http_client.get(percorso)

        assert risposta.status_code == inesistente.status_code == 404
        # Lo stesso messaggio della pagina di NiceGUI per un percorso sconosciuto.
        assert "404: Not Found" in inesistente.text
        assert "404: Not Found" in risposta.text
        assert "Estrazione in attesa" not in risposta.text
