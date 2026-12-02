"""Tracer del salvataggio scontrino: caricare la foto e vederla in coda (ticket 04).

Utente di test di NiceGUI, Postgres usa e getta, Storage finto. Si guarda ciò che vede
l'utente, ciò che c'è nello Storage e ciò che c'è nel database dopo il caricamento.
"""

import hashlib
import io
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from nicegui import app as nicegui_app
from nicegui import ui
from nicegui.testing import User
from PIL import Image
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda, crea_profilo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.storage import ErroreStorage, StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # come in nicegui_main.py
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


async def _invia(user: User, nome: str, content_type: str, contenuto: bytes) -> None:
    """Apre la pagina di caricamento e le consegna un file come farebbe il browser."""
    await user.open("/scontrini/carica")
    caricamento = user.find(marker="caricamento").elements.pop()
    assert isinstance(caricamento, ui.upload)
    await caricamento.handle_uploads([ui.upload.SmallFileUpload(nome, content_type, contenuto)])


async def _arrivo_al_job(user: User) -> uuid.UUID:
    await user.should_see(marker="stato-job", retries=ATTESA)
    percorso = user.back_history[-1]
    assert percorso.startswith(PREFISSO_JOB)
    return uuid.UUID(percorso.removeprefix(PREFISSO_JOB))


async def _carica(user: User, nome: str) -> tuple[bytes, uuid.UUID]:
    """Carica un file sintetico e restituisce i suoi byte e l'id del `Job` della pagina d'arrivo."""
    contenuto = (SINTETICI / nome).read_bytes()
    await _invia(user, nome, "image/png", contenuto)
    return contenuto, await _arrivo_al_job(user)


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


# --- File respinti, Storage che fallisce, caricamento spento (ticket 07) ---------------------

CINQUE_MB = 5 * 1024 * 1024
MESSAGGIO_DIMENSIONE = "File troppo grande: il massimo è 5 MB."
MESSAGGIO_FORMATO = "Formato non accettato: carica una foto o uno screenshot JPEG, PNG o WEBP."
MESSAGGIO_STORAGE = "Caricamento non riuscito, riprova."
MESSAGGIO_SPENTO = "Caricamento momentaneamente non disponibile."
PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _convertito(formato: str) -> bytes:
    """Lo scontrino sintetico semplice nel formato chiesto."""
    buffer = io.BytesIO()
    with Image.open(SINTETICI / "semplice.png") as immagine:
        immagine.convert("RGB").save(buffer, format=formato)
    return buffer.getvalue()


async def _nessun_job_e_storage_vuoto(fabbrica: Fabbrica, storage: StorageFinto) -> None:
    assert await _job(fabbrica) == []
    assert storage.oggetti == {}


async def _invia_semplice(user: User) -> None:
    contenuto = (SINTETICI / "semplice.png").read_bytes()
    await _invia(user, "semplice.png", "image/png", contenuto)


async def test_un_file_di_5_mb_piu_1_byte_e_respinto_con_il_messaggio_della_dimensione(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    png = (SINTETICI / "semplice.png").read_bytes()
    contenuto = png + b"\0" * (CINQUE_MB + 1 - len(png))
    await _entra(user)

    await _invia(user, "semplice.png", "image/png", contenuto)

    await user.should_see(MESSAGGIO_DIMENSIONE, retries=ATTESA)
    await user.should_not_see(marker="stato-job")
    await _nessun_job_e_storage_vuoto(fabbrica, storage)


@pytest.mark.parametrize(
    ("nome", "content_type", "contenuto"),
    [
        pytest.param("scontrino.jpg", "image/jpeg", b"non sono una foto", id="testo-come-jpg"),
        pytest.param("scontrino.pdf", "application/pdf", PDF, id="pdf"),
        pytest.param("scontrino.gif", "image/gif", _convertito("GIF"), id="gif"),
    ],
)
async def test_un_formato_non_accettato_e_respinto_con_il_messaggio_del_formato(
    user: User,
    fabbrica: Fabbrica,
    storage: StorageFinto,
    nome: str,
    content_type: str,
    contenuto: bytes,
) -> None:
    await _entra(user)

    await _invia(user, nome, content_type, contenuto)

    await user.should_see(MESSAGGIO_FORMATO, retries=ATTESA)
    await user.should_not_see(marker="stato-job")
    await _nessun_job_e_storage_vuoto(fabbrica, storage)


@pytest.mark.parametrize(
    ("nome", "content_type", "contenuto"),
    [
        pytest.param("scontrino.jpg", "image/jpeg", _convertito("JPEG"), id="jpeg"),
        pytest.param("scontrino.webp", "image/webp", _convertito("WEBP"), id="webp"),
        # Decide il contenuto: un PNG con nome e content type da PDF è un PNG.
        pytest.param(
            "scontrino.pdf",
            "application/pdf",
            (SINTETICI / "semplice.png").read_bytes(),
            id="png-chiamato-pdf",
        ),
    ],
)
async def test_jpeg_png_e_webp_sono_accettati_dal_contenuto(
    user: User, storage: StorageFinto, nome: str, content_type: str, contenuto: bytes
) -> None:
    await _entra(user)

    await _invia(user, nome, content_type, contenuto)

    job_id = await _arrivo_al_job(user)
    assert storage.oggetti == {f"{UID}/{job_id}": contenuto}


class StorageGuasto(StorageFinto):
    """Lo Storage che non risponde: ogni caricamento fallisce."""

    async def carica(self, percorso: str, contenuto: bytes, content_type: str) -> None:
        raise ErroreStorage("Storage: carica non riuscita (HTTP 503)")


@pytest.mark.parametrize("storage", [StorageGuasto()])
async def test_se_lo_storage_fallisce_la_pagina_dice_di_riprovare_e_non_accoda_nulla(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _entra(user)

    await _invia_semplice(user)

    await user.should_see(MESSAGGIO_STORAGE, retries=ATTESA)
    await user.should_not_see(marker="stato-job")
    await _nessun_job_e_storage_vuoto(fabbrica, storage)


@pytest.fixture
def _caricamento_spento() -> Iterator[None]:
    nicegui_app.state.caricamento_acceso_di_test = False
    yield
    del nicegui_app.state.caricamento_acceso_di_test


@pytest.fixture
def user_caricamento_spento(_caricamento_spento: None, user: User) -> User:
    # `_caricamento_spento` prima: il main file lo legge quando il `user` lo esegue.
    return user


async def test_con_il_caricamento_spento_la_pagina_lo_dice_e_un_caricamento_non_accoda_nulla(
    user_caricamento_spento: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    user = user_caricamento_spento
    await _entra(user)

    await user.open("/scontrini/carica")
    await user.should_see(MESSAGGIO_SPENTO)
    await _invia_semplice(user)

    await user.should_see(MESSAGGIO_SPENTO, retries=ATTESA)
    await user.should_not_see(marker="stato-job")
    await _nessun_job_e_storage_vuoto(fabbrica, storage)


async def test_con_il_caricamento_spento_un_job_gia_in_coda_viene_eseguito_dal_worker(
    user_caricamento_spento: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    user = user_caricamento_spento
    contenuto = (SINTETICI / "semplice.png").read_bytes()
    job_id = await carica_scontrino(
        fabbrica, storage, user_id=UID, contenuto=contenuto, content_type="image/png"
    )
    await _entra(user)
    await user.open("/scontrini/carica")
    await user.should_see(MESSAGGIO_SPENTO)
    semplice = json.loads((SINTETICI / "semplice.json").read_text())
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([risposta_finta(semplice)]),
        orologio=lambda: ADESSO,
    )

    assert await worker.passo() is True

    assert [(r["id"], r["stato"]) for r in await _job(fabbrica)] == [(job_id, "done")]
