import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from spesometro_db import create_engine, create_session_factory, utente_ammesso
from spesometro_db.engine import database_raggiungibile
from spesometro_web import Connettore, ModelliInUso, ServizioLista, crea_worker, mount_ui
from spesometro_web.accesso import accedi
from spesometro_web.config import Impostazioni
from spesometro_web.limite import LimiteTentativi
from spesometro_web.lista.servizio import checkpointer_postgres
from spesometro_web.orologio import orologio_utc
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.storage import BUCKET_VOLANTINI, ClienteSupabaseStorage
from spesometro_web.supabase_auth import ClienteSupabaseAuth
from spesometro_web.volantini.caricamento import CARICAMENTO_MASSIMO_BYTE

# Senza una variabile obbligatoria (comprese le chiavi dei provider scelti con
# `VISION_PROVIDER` e `TEXT_PROVIDER`) l'app non parte e l'errore la nomina.
impostazioni = Impostazioni.da_ambiente()

# Un solo engine condiviso (pool entro il limite di `spesometro_db`).
_engine = create_engine(impostazioni.database_url, pool_size=3)
_session_factory = create_session_factory(_engine)
_storage = ClienteSupabaseStorage(impostazioni.supabase_url, impostazioni.supabase_chiave_segreta)
_storage_volantini = ClienteSupabaseStorage(
    impostazioni.supabase_url, impostazioni.supabase_chiave_segreta, bucket=BUCKET_VOLANTINI
)
# Il grafo della lista (ADR 0026): il checkpointer su Postgres arriva nel `lifespan`.
_servizio_lista = ServizioLista(
    session_factory=_session_factory, ricalcolo=ricalcola_magazzino_dopo
)

# Il connettore MCP (ADR 0038), solo con `MCP_INDIRIZZO`.
_connettore = (
    None
    if impostazioni.mcp_indirizzo is None
    else Connettore(
        session_factory=_session_factory,
        indirizzo=impostazioni.mcp_indirizzo,
        segreto=impostazioni.storage_secret,
        orologio=orologio_utc,
        caricamento_acceso=impostazioni.caricamento_acceso,
    )
)


@asynccontextmanager
async def _ciclo_di_vita(app: FastAPI) -> AsyncIterator[None]:
    # Il worker: un solo task asyncio accanto all'engine (SPEC §7, ADR 0009).
    worker = crea_worker(
        session_factory=_session_factory,
        storage=_storage,
        provider=impostazioni.provider,
        provider_testo=impostazioni.provider_testo,
        orologio=orologio_utc,
        storage_volantini=_storage_volantini,
        incorporatore=impostazioni.incorporatore,
        catalogo_user_id=impostazioni.catalogo_user_id,
        demo_user_id=impostazioni.demo_user_id,
    )
    app.state.worker = asyncio.create_task(worker.esegui(), name="worker")
    try:
        # Pool psycopg proprio per il checkpointer (2 connessioni, pooler 5432): si apre senza
        # aspettare il database, quindi col database giù l'app parte lo stesso.
        async with (
            checkpointer_postgres(impostazioni.database_url) as checkpointer,
            contextlib.nullcontext() if _connettore is None else _connettore.acceso(),
        ):
            _servizio_lista.imposta_checkpointer(checkpointer)
            try:
                yield
            finally:
                _servizio_lista.imposta_checkpointer(None)
    finally:
        # Prima si ferma il worker (cancellato e atteso), poi si chiudono pool ed engine.
        app.state.worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await app.state.worker
        await _engine.dispose()


# Oltre il limite 413, senza consegnare nulla alla pagina: vale per ogni rotta, anche dentro
# NiceGUI; il connettore tiene il suo, più stretto (ADR 0044).
app = FastAPI(title="Spesometro", lifespan=_ciclo_di_vita, max_body_size=CARICAMENTO_MASSIMO_BYTE)


@app.api_route("/vivo", methods=["GET", "HEAD"])
async def vivo() -> JSONResponse:
    """200 se il processo risponde, senza toccare il database: è il controllo di Render, che
    riavvia l'app a ogni risposta di errore ripetuta (ADR 0047). Il database lo prova `/health`."""
    return JSONResponse({"status": "vivo"})


# `/health` per la sentinella e UptimeRobot (guardrail S4): prova il database, entro 2 secondi.
TIMEOUT_HEALTH_S = 2.0


@app.api_route("/health", methods=["GET", "HEAD"])
async def health() -> JSONResponse:
    """200 `{"status": "ok"}` se il database risponde a `SELECT 1` entro 2 s, altrimenti 503
    `{"status": "db"}`. Anche `HEAD`, che molti monitor usano."""
    if await database_raggiungibile(_engine, entro_s=TIMEOUT_HEALTH_S):
        return JSONResponse({"status": "ok"})
    return JSONResponse({"status": "db"}, status_code=503)


# Le route FastAPI vanno registrate prima del mount: NiceGUI occupa "/".
mount_ui(
    app,
    storage_secret=impostazioni.storage_secret,
    solo_https=True,
    accedi=partial(
        accedi,
        supabase=ClienteSupabaseAuth(
            impostazioni.supabase_url, impostazioni.supabase_chiave_pubblicabile
        ),
        ammesso=partial(utente_ammesso, _session_factory),
        orologio=orologio_utc,
        limite=LimiteTentativi(),  # una sola istanza: stato del processo
    ),
    session_factory=_session_factory,
    storage=_storage,
    storage_volantini=_storage_volantini,
    orologio=orologio_utc,
    # Kill switch dell'upload: solo la pagina di caricamento; il worker non lo riceve.
    caricamento_acceso=impostazioni.caricamento_acceso,
    caricamento_volantini_acceso=impostazioni.caricamento_volantini_acceso,
    servizio_lista=_servizio_lista,
    demo_user_id=impostazioni.demo_user_id,
    limiti=impostazioni.limiti,
    catalogo_user_id=impostazioni.catalogo_user_id,
    # Chat da `CHAT_PROVIDER`, embedding Mistral; tutti e due solo con `MISTRAL_API_KEY`.
    provider_chat=impostazioni.provider_chat,
    incorporatore=impostazioni.incorporatore,
    privacy_titolare=impostazioni.privacy_titolare,
    privacy_contatto=impostazioni.privacy_contatto,
    connettore_mcp=_connettore,
    # I modelli configurati, nominati in `/come-funziona` (mai scritti fissi).
    modelli=ModelliInUso(
        visione=impostazioni.provider.modello,
        testo=impostazioni.provider_testo.modello,
        chat=None if impostazioni.provider_chat is None else impostazioni.provider_chat.modello,
    ),
)
