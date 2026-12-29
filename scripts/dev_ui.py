"""Server di sviluppo della UI: Postgres locale, accesso finto, storico sintetico della demo.

Solo per guardare le pagine (screenshot, detector di Impeccable, prove a mano): non entra
nell'immagine Docker e l'app non lo importa mai. Parte solo con `DEV_UI=1`. Nessuna credenziale,
nessun dato reale: il database è un Postgres usa e getta riempito dal seed della demo (ADR 0028).

Uso, dalla radice del repo:

    docker run -d --rm --name spesometro-dev -e POSTGRES_PASSWORD=dev \
        -p 127.0.0.1:55432:5432 pgvector/pgvector:pg17
    export DATABASE_URL=postgresql://postgres:dev@127.0.0.1:55432/postgres
    export DEMO_USER_ID=11111111-2222-3333-4444-555555555555
    uv run alembic -c packages/db/alembic.ini upgrade head
    uv run python -m spesometro_db.demo $DEMO_USER_ID
    DEV_UI=1 uv run uvicorn --app-dir scripts dev_ui:app --port 8080

Poi http://localhost:8080/login con una email qualunque e la password `dev`.
Gli screenshot: `node scripts/screenshot_ui.js` (Playwright, server acceso).
Storage finto, chat non configurata, worker spento: caricamenti e chat non arrivano in fondo.
"""

import os
import uuid

from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_db import create_engine, create_session_factory
from spesometro_web import ServizioLista, mount_ui
from spesometro_web.esiti import CredenzialiErrate, Esito, Riuscito
from spesometro_web.orologio import orologio_utc
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.storage import StorageFinto

if os.environ.get("DEV_UI") != "1":
    raise SystemExit("dev_ui.py è solo per lo sviluppo: avvialo con DEV_UI=1.")

PASSWORD_DI_SVILUPPO = "dev"
UTENTE = uuid.UUID(os.environ["DEMO_USER_ID"])


async def accedi(email: str, password: str, indirizzo: str) -> Esito:
    if password == PASSWORD_DI_SVILUPPO:
        return Riuscito(user_id=UTENTE, email=email or "demo@spesometro.invalid")
    return CredenzialiErrate()


app = FastAPI(title="Spesometro (sviluppo)")
_session_factory = create_session_factory(create_engine(os.environ["DATABASE_URL"], pool_size=3))
_lista = ServizioLista(session_factory=_session_factory, ricalcolo=ricalcola_magazzino_dopo)
_lista.imposta_checkpointer(InMemorySaver())

mount_ui(
    app,
    storage_secret="solo-per-lo-sviluppo",
    accedi=accedi,
    session_factory=_session_factory,
    storage=StorageFinto(),
    storage_volantini=StorageFinto(),
    orologio=orologio_utc,
    limiti=LIMITI_DEFAULT,
    servizio_lista=_lista,
    demo_user_id=UTENTE,
    privacy_titolare="Titolare di prova",
    privacy_contatto="privacy@example.invalid",
)
