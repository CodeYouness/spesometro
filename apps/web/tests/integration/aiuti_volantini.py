"""Aiuti comuni dei test `integration` dei volantini: pagine sintetiche, upload, worker.

Nessun volantino reale (ADR 0011): le pagine sono immagini generate qui, i PDF li genera
Pillow dalle stesse pagine.
"""

import io
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from nicegui import ui
from nicegui.testing import User
from PIL import Image, ImageDraw
from spesometro_core.provider.base import RispostaProvider
from spesometro_core.provider.chat import Incorporatore
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_web.salvataggio import Worker, crea_worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # come in nicegui_main.py
ATTESA = 30
type Fabbrica = async_sessionmaker[AsyncSession]


def pagina_sintetica(numero: int, *, lato: int = 400, formato: str = "PNG") -> bytes:
    """Una pagina di volantino finta: un rettangolo con il numero, diversa per ogni numero."""
    immagine = Image.new("RGB", (lato, int(lato * 1.4)), (255, 255 - numero % 200, 200))
    ImageDraw.Draw(immagine).text((20, 20), f"Pagina {numero} offerta 1,29", fill=(0, 0, 0))
    buffer = io.BytesIO()
    immagine.save(buffer, format=formato)
    return buffer.getvalue()


def pdf_sintetico(pagine: int, *, lato: int = 400) -> bytes:
    immagini = [
        Image.open(io.BytesIO(pagina_sintetica(n, lato=lato))).convert("RGB")
        for n in range(1, pagine + 1)
    ]
    buffer = io.BytesIO()
    immagini[0].save(buffer, format="PDF", save_all=True, append_images=immagini[1:])
    return buffer.getvalue()


def offerta(testo: str = "Latte intero", prezzo: str = "1.29", **campi: Any) -> dict[str, Any]:
    return {"testo_grezzo": testo, "prezzo_confezione": prezzo, "condizione": "nessuna"} | campi


def risposta_pagina(*offerte: dict[str, Any]) -> RispostaProvider:
    return risposta_finta({"offerte": list(offerte)})


async def entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def invia(user: User, file: Sequence[tuple[str, str, bytes]]) -> None:
    """Apre il caricamento dei volantini e consegna i file come farebbe il browser."""
    await user.open("/volantini/carica")
    caricamento = user.find(marker="caricamento-volantino").elements.pop()
    assert isinstance(caricamento, ui.upload)
    await caricamento.handle_uploads(
        [ui.upload.SmallFileUpload(nome, tipo, contenuto) for nome, tipo, contenuto in file]
    )


def immagini(n: int) -> list[tuple[str, str, bytes]]:
    return [(f"p{i:02d}.png", "image/png", pagina_sintetica(i)) for i in range(1, n + 1)]


def worker(
    fabbrica: Fabbrica,
    storage_volantini: StorageFinto,
    risposte: Sequence[RispostaProvider | Exception] = (),
    *,
    risposte_testo: Sequence[RispostaProvider | Exception] | None = None,
    incorporatore: Incorporatore | None = None,
    adesso: datetime = ADESSO,
) -> tuple[Worker, ProviderFinto]:
    provider = ProviderFinto(risposte)
    return (
        crea_worker(
            session_factory=fabbrica,
            storage=StorageFinto(),
            provider=provider,
            provider_testo=None if risposte_testo is None else ProviderFinto(risposte_testo),
            orologio=lambda: adesso,
            storage_volantini=storage_volantini,
            incorporatore=incorporatore,
        ),
        provider,
    )


async def esegui_tutto(w: Worker, massimo: int = 50) -> int:
    """Passi del worker finché la coda dei tipi che sa eseguire è vuota; quanti `Job`."""
    fatti = 0
    while fatti < massimo and await w.passo():
        fatti += 1
    return fatti


async def righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings())


def preparazione_della_pagina(user: User) -> uuid.UUID:
    percorso = user.back_history[-1]
    assert percorso.startswith("/volantini/preparazione/"), percorso
    return uuid.UUID(percorso.removeprefix("/volantini/preparazione/"))


def scrivi(user: User, marker: str, valore: Any) -> None:
    """Scrive nel campo come l'utente: il valore sostituisce quello di prima."""
    elemento = user.find(marker=marker).elements.pop()
    with user.client:  # type: ignore[union-attr]
        elemento.value = valore  # type: ignore[attr-defined]


def compila_testata(user: User, catena: str = "lidl") -> None:
    scrivi(user, "campo-catena", catena)
    scrivi(user, "campo-validita-da", "2026-11-23")
    scrivi(user, "campo-validita-a", "2026-11-29")


async def crea_flyer(fabbrica: Fabbrica, user_id: uuid.UUID, **campi: Any) -> uuid.UUID:
    """Un `Flyer` scritto direttamente (per i test che non passano dal caricamento)."""
    from spesometro_db.models import Flyer
    from sqlalchemy import insert

    valori: dict[str, Any] = {
        "user_id": user_id,
        "catena": "lidl",
        "validita_da": datetime(2026, 11, 23).date(),
        "validita_a": datetime(2026, 11, 29).date(),
        "tipo": "settimanale",
        "sha256": uuid.uuid4().hex,
        "numero_pagine": 1,
    } | campi
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Flyer).values(**valori).returning(Flyer.id))


async def volantino_in_estrazione(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, pagine: int = 2, *, catena: str = "lidl"
) -> uuid.UUID:
    """Un volantino confermato con i suoi `Job` di pagina in coda e le pagine nel bucket, senza
    passare dalla UI: preparazione `done` da confermare, poi `conferma_testata`."""
    from spesometro_core import Catena, TipoVolantino
    from spesometro_core.testata_volantino import TestataConfermata
    from spesometro_db import accoda, completa, crea_profilo, prendi_prossimo
    from spesometro_db.volantini import TIPO_PREPARAZIONE, Confermato, conferma_testata

    await crea_profilo(fabbrica, UID)  # di solito lo crea il login
    job_id = await accoda(
        fabbrica,
        user_id=UID,
        tipo=TIPO_PREPARAZIONE,
        payload={"impronta": uuid.uuid4().hex},
    )
    preso = await prendi_prossimo(fabbrica, [TIPO_PREPARAZIONE], adesso=ADESSO)
    assert preso is not None and preso.id == job_id
    percorsi = [f"{UID}/{job_id}/pagina-{n:03d}" for n in range(1, pagine + 1)]
    for n, percorso in enumerate(percorsi, start=1):
        await storage_volantini.carica(percorso, pagina_sintetica(n), "image/png")
    await completa(
        fabbrica,
        job_id,
        {"esito": "da_confermare", "pagine": percorsi, "numero_pagine": pagine, "testata": None},
    )
    testata = TestataConfermata(
        catena=Catena(catena),
        insegna=None,
        validita_da=datetime(2026, 11, 23).date(),
        validita_a=datetime(2026, 11, 29).date(),
        tipo=TipoVolantino.SETTIMANALE,
        incluso=True,
        url_origine=None,
    )
    esito = await conferma_testata(fabbrica, user_id=UID, job_id=job_id, testata=testata)
    assert isinstance(esito, Confermato)
    return esito.flyer_id


async def crea_gruppo(fabbrica: Fabbrica, nome: str, unita_base: str = "L") -> uuid.UUID:
    """Un `ProductGroup` dell'utente di test, come lo lascerebbe il matching di uno scontrino."""
    from spesometro_db import crea_profilo
    from spesometro_db.models import ProductGroup
    from sqlalchemy import insert

    await crea_profilo(fabbrica, UID)
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=UID,
                nome=nome,
                categoria="altro",
                unita_base=unita_base,
                tipo_durata="durata_stimata",
            )
            .returning(ProductGroup.id)
        )
