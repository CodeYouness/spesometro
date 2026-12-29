"""Errori dell'estrazione: fallimento subito o nuovi tentativi (ticket 09).

Postgres usa e getta, Storage finto, `ProviderFinto` con il JSON sintetico (rotto, rifiutato,
troncato) o con un errore di rete programmato. Si guarda il `Job` nel database, l'originale nello
Storage finto e le chiamate al `Provider` dopo i passi del worker.
"""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import JobPreso, accoda, crea_profilo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import TIPO_ESTRAZIONE, carica_scontrino
from spesometro_web.salvataggio.esecuzione import esegui_estrazione
from spesometro_web.salvataggio.worker import Worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
SCONTRINO = json.loads((SINTETICI / "semplice.json").read_text())
RICHIESTA = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")

type Fabbrica = async_sessionmaker[AsyncSession]


def _valori(nodo: Any) -> set[str]:
    """I valori di testo del JSON (abbastanza lunghi da non confondersi con indici e codici)."""
    if isinstance(nodo, dict):
        return set().union(*(_valori(v) for v in nodo.values()))
    if isinstance(nodo, list):
        return set().union(set(), *(_valori(v) for v in nodo))
    return {nodo} if isinstance(nodo, str) and len(nodo) >= 4 else set()


async def _carica(fabbrica: Fabbrica, storage: StorageFinto) -> tuple[uuid.UUID, str]:
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "semplice.png").read_bytes(),
        content_type="image/png",
    )
    return job_id, f"{UID}/{job_id}"


async def _job(fabbrica: Fabbrica, job_id: uuid.UUID) -> RowMapping:
    async with fabbrica() as session:
        risultato = await session.execute(
            text("SELECT stato, tentativi, risultato, errore FROM job WHERE id = :id"),
            {"id": job_id},
        )
        return risultato.mappings().one()


class _Orologio:
    """Un orologio fermo che i test spostano in avanti."""

    def __init__(self) -> None:
        self.adesso = ADESSO

    def __call__(self) -> datetime:
        return self.adesso

    def avanza(self, quanto: timedelta) -> None:
        self.adesso += quanto


def _worker(fabbrica: Fabbrica, storage: StorageFinto, provider: ProviderFinto) -> Worker:
    return crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )


ROTTO = {**SCONTRINO, "totale": "undici e quaranta"}


@pytest.mark.parametrize(
    ("risposta", "tipo"),
    [
        (risposta_finta(ROTTO), "OutputNonValido"),
        (risposta_finta(SCONTRINO, motivo_arresto=MotivoArresto.RIFIUTO), "RifiutoDelModello"),
        (risposta_finta(SCONTRINO, motivo_arresto=MotivoArresto.TRONCATA), "RispostaTroncata"),
    ],
    ids=["output_non_valido", "rifiuto", "troncata"],
)
async def test_un_errore_tipizzato_fallisce_subito_con_il_costo_e_l_originale_eliminato(
    fabbrica: Fabbrica,
    storage: StorageFinto,
    caplog: pytest.LogCaptureFixture,
    risposta: Any,
    tipo: str,
) -> None:
    job_id, percorso = await _carica(fabbrica, storage)
    provider = ProviderFinto([risposta])
    caplog.set_level(logging.DEBUG)

    assert await _worker(fabbrica, storage, provider).passo() is True

    job = await _job(fabbrica, job_id)
    assert job["stato"] == "failed"
    assert job["tentativi"] == 1
    assert job["errore"].startswith(tipo)
    assert Decimal(job["risultato"]["costo_usd"]) > 0
    assert job["risultato"]["tentativi"] == 1
    assert len(provider.chiamate) == 1
    assert percorso not in storage.oggetti
    # Mai valori del JSON sintetico, né in `errore` né nei log.
    for valore in _valori(ROTTO) | _valori(SCONTRINO):
        assert valore not in job["errore"]
        assert valore not in caplog.text
    # Nessun nuovo tentativo: il passo dopo non trova nulla.
    assert await _worker(fabbrica, storage, provider).passo() is False


async def test_un_file_che_non_e_un_immagine_fallisce_senza_chiamare_il_provider(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await crea_profilo(fabbrica, UID)
    percorso = f"{UID}/non-immagine"
    storage.oggetti[percorso] = b"%PDF-1.7 non sono una foto"
    job_id = await accoda(
        fabbrica, user_id=UID, tipo=TIPO_ESTRAZIONE, payload={"percorso": percorso}
    )
    provider = ProviderFinto([])

    assert await _worker(fabbrica, storage, provider).passo() is True

    job = await _job(fabbrica, job_id)
    assert job["stato"] == "failed"
    assert job["errore"].startswith("ErroreImmagine")
    assert job["risultato"] is None  # un errore d'immagine non ha costo
    assert provider.chiamate == []
    assert percorso not in storage.oggetti


async def test_dopo_un_errore_passeggero_il_job_aspetta_prima_del_nuovo_tentativo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # Uno Storage che risponde 503 per qualche secondo non deve bruciare i tre tentativi.
    job_id, percorso = await _carica(fabbrica, storage)
    provider = ProviderFinto(
        [anthropic.APIConnectionError(request=RICHIESTA), risposta_finta(SCONTRINO)]
    )
    orologio = _Orologio()
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=orologio
    )

    assert await worker.passo() is True
    assert await worker.passo() is False  # subito dopo: il Job aspetta
    orologio.avanza(timedelta(seconds=29))
    assert await worker.passo() is False
    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["tentativi"]) == ("pending", 1)
    assert len(provider.chiamate) == 1

    orologio.avanza(timedelta(seconds=1))
    assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["tentativi"]) == ("done", 2)
    assert percorso in storage.oggetti


async def test_un_errore_di_rete_rimette_in_coda_e_al_terzo_tentativo_fallisce(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id, percorso = await _carica(fabbrica, storage)
    contenuto = storage.oggetti[percorso]
    provider = ProviderFinto([anthropic.APIConnectionError(request=RICHIESTA) for _ in range(3)])
    orologio = _Orologio()
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=orologio
    )

    assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["tentativi"], job["errore"]) == ("pending", 1, None)
    assert storage.oggetti[percorso] == contenuto

    orologio.avanza(timedelta(minutes=1))
    assert await worker.passo() is True
    assert (await _job(fabbrica, job_id))["stato"] == "pending"
    assert percorso in storage.oggetti

    orologio.avanza(timedelta(minutes=2))
    assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["tentativi"]) == ("failed", 3)
    assert job["errore"] == "APIConnectionError"
    assert job["risultato"] is None
    assert len(provider.chiamate) == 3
    assert percorso not in storage.oggetti
    assert await worker.passo() is False


async def test_un_errore_dello_storage_nello_scaricamento_e_passeggero(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # L'oggetto assente: lo Storage finto risponde con `ErroreStorage`, come per ogni guasto.
    await crea_profilo(fabbrica, UID)
    job_id = await accoda(
        fabbrica, user_id=UID, tipo=TIPO_ESTRAZIONE, payload={"percorso": f"{UID}/assente"}
    )
    provider = ProviderFinto([])
    orologio = _Orologio()
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=orologio
    )

    assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["tentativi"]) == ("pending", 1)

    for _ in range(2):
        orologio.avanza(timedelta(minutes=2))
        assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert (job["stato"], job["errore"]) == ("failed", "ErroreStorage")
    assert provider.chiamate == []


# --- Un'esecuzione arrivata tardi (lease scaduto, `Job` rieseguito) -------------------------


@pytest.mark.parametrize(
    "risposta",
    [
        risposta_finta(SCONTRINO, motivo_arresto=MotivoArresto.RIFIUTO),
        anthropic.APIConnectionError(request=RICHIESTA),
    ],
    ids=["errore_tipizzato", "errore_passeggero"],
)
async def test_un_esecuzione_arrivata_tardi_non_tocca_la_bozza_ne_il_suo_originale(
    fabbrica: Fabbrica, storage: StorageFinto, risposta: Any
) -> None:
    job_id, percorso = await _carica(fabbrica, storage)
    tardiva = JobPreso(
        id=job_id, user_id=UID, tipo=TIPO_ESTRAZIONE, payload={"percorso": percorso}, tentativi=1
    )
    # Un'altra esecuzione ha già prodotto la bozza da confermare.
    worker = _worker(fabbrica, storage, ProviderFinto([risposta_finta(SCONTRINO)]))
    assert await worker.passo() is True
    prima = await _job(fabbrica, job_id)
    assert prima["risultato"]["esito"] == "da_confermare"

    await esegui_estrazione(
        tardiva,
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([risposta]),
        orologio=lambda: ADESSO,
    )

    assert await _job(fabbrica, job_id) == prima
    assert percorso in storage.oggetti


async def test_un_tentativo_interrotto_dalla_rete_lascia_il_costo_delle_chiamate_riuscite(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    """La prima lettura non quadra e si paga, la correzione cade per la rete: il `Job` torna in
    coda col suo costo, e l'esecuzione riuscita dopo aggiunge il proprio."""
    job_id, _ = await _carica(fabbrica, storage)
    non_quadra = risposta_finta({**SCONTRINO, "totale": "99.99"})
    provider = ProviderFinto(
        [non_quadra, httpx2.ConnectError("rete", request=RICHIESTA), risposta_finta(SCONTRINO)]
    )
    orologio = _Orologio()
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=orologio
    )

    assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert job["stato"] == "pending"
    speso = Decimal(job["risultato"]["costo_tentativi_usd"])
    assert speso > 0

    orologio.avanza(timedelta(minutes=5))
    assert await worker.passo() is True
    job = await _job(fabbrica, job_id)
    assert job["stato"] == "done"
    assert Decimal(job["risultato"]["costo_tentativi_usd"]) == speso
    assert Decimal(job["risultato"]["costo_usd"]) == speso  # una chiamata, stessi token
