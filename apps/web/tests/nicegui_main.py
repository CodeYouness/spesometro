"""Main file per l'utente di test di NiceGUI (opzione `main_file` in pyproject).

Rieseguito a ogni test: monta la UI con una funzione di accesso finta, deterministica
sulla password (`giusta`, `offline`, `bloccato`, qualunque altra cosa = credenziali errate).
L'orologio è fisso; i test che spostano il tempo cambiano `app.state.orologio_di_test.adesso`
o scrivono in sessione.

Database e Storage: i test `integration` (`tests/integration/conftest.py`) mettono in
`app.state.dipendenze_di_test` la session factory del Postgres usa e getta e uno Storage finto.
Senza, un engine su un URL finto che non si connette mai (l'engine è pigro), uno Storage finto
vuoto e letture finte e vuote delle bozze aperte e del matching (la home non tocca il
database): i test del login girano senza Docker.
"""

import uuid
from datetime import UTC, datetime

from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver
from nicegui import app, ui
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_db import create_engine, create_session_factory
from spesometro_db.revisione import FormatoDaConfermare
from spesometro_db.sessioni import SessioneAperta
from spesometro_web import ServizioLista, mount_ui
from spesometro_web.archivio_sessioni import Guasto
from spesometro_web.cornice import cornice
from spesometro_web.demo import LetturaLavori
from spesometro_web.esiti import (
    CredenzialiErrate,
    Esito,
    Riuscito,
    ServizioNonDisponibile,
    TentativoInCorso,
    TroppiTentativi,
)
from spesometro_web.matching.riprova import LetturaMatchingHome, StatoMatchingHome
from spesometro_web.revisione.formati_home import FormatiHome
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.salvataggio.letture import BozzaAperta, LetturaBozzeAperte
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.storage import StorageFinto
from spesometro_web.volantini.home import LetturaVolantiniHome, nessun_volantino

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
DATABASE_URL_FINTO = "postgresql://u:p@localhost:5432/db"


async def accedi_finto(email: str, password: str, indirizzo: str) -> Esito:
    if password == "giusta":
        return Riuscito(user_id=UID, email=email)
    if password == "offline":
        return ServizioNonDisponibile()
    if password == "bloccato":
        return TroppiTentativi()
    if password == "in corso":
        return TentativoInCorso()
    if password == "indirizzo":  # l'indirizzo passato dalla pagina si legge nell'intestazione
        return Riuscito(user_id=UID, email=indirizzo)
    return CredenzialiErrate()


class OrologioDiTest:
    def __init__(self) -> None:
        self.adesso = ADESSO

    def __call__(self) -> datetime:
        return self.adesso


orologio = app.state.orologio_di_test = OrologioDiTest()
fastapi_app = FastAPI()


@fastapi_app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def nessuna_bozza(user_id: uuid.UUID) -> list[BozzaAperta]:
    return []


async def nessun_matching(user_id: uuid.UUID) -> StatoMatchingHome:
    return StatoMatchingHome(elementi_in_revisione=0)


async def nessun_formato(user_id: uuid.UUID) -> list[FormatoDaConfermare]:
    return []


async def formato_senza_database(*_: object) -> None:
    raise ConnectionRefusedError("nessun database nei test unitari")


async def database_giu(user_id: uuid.UUID) -> int:
    raise ConnectionRefusedError("nessun database nei test unitari")


class ArchivioInMemoria:
    """Le sessioni aperte senza database; `guasto` lo mettono i test del database giù."""

    def __init__(self) -> None:
        self.aperte: dict[str, SessioneAperta] = {}
        self.letture = 0
        self.guasto = False

    async def salva(self, id_sessione: str, aperta: SessioneAperta) -> bool:
        if not self.guasto:
            self.aperte[id_sessione] = aperta
        return not self.guasto

    async def leggi(self, id_sessione: str) -> SessioneAperta | Guasto | None:
        self.letture += 1
        return Guasto() if self.guasto else self.aperte.get(id_sessione)

    async def elimina(self, id_sessione: str) -> bool:
        if not self.guasto:
            self.aperte.pop(id_sessione, None)
        return not self.guasto


dipendenze = getattr(app.state, "dipendenze_di_test", None)
if dipendenze is None:
    session_factory = create_session_factory(create_engine(DATABASE_URL_FINTO, pool_size=1))
    storage = StorageFinto()
    # La home elenca le bozze aperte: senza database, una lettura finta e vuota, salvo i test
    # che ne mettono una in `app.state` prima di eseguirlo.
    bozze_aperte: LetturaBozzeAperte | None = getattr(
        app.state, "bozze_aperte_di_test", nessuna_bozza
    )
    # Lo stesso per i contatori del matching.
    matching_home: LetturaMatchingHome | None = getattr(
        app.state, "matching_home_di_test", nessun_matching
    )
    volantini_home: LetturaVolantiniHome | None = nessun_volantino
    formati_home: FormatiHome | None = getattr(
        app.state,
        "formati_home_di_test",
        FormatiHome(nessun_formato, formato_senza_database, formato_senza_database),
    )
    # I lavori della fascia demo: come col database giù (la fascia resta senza conteggio).
    lavori_demo: LetturaLavori | None = database_giu
    archivio: ArchivioInMemoria | None = ArchivioInMemoria()
else:
    session_factory, storage = dipendenze
    bozze_aperte = None  # la lettura vera, sul Postgres usa e getta
    matching_home = None
    volantini_home = None
    formati_home = None
    lavori_demo = None
    archivio = None
app.state.archivio_di_test = archivio

# Il grafo della lista con un checkpointer in memoria, salvo i test che ne tolgono uno
# (`None` in `app.state.checkpointer_di_test`) per la pagina «non disponibile».
servizio_lista = ServizioLista(session_factory=session_factory, ricalcolo=ricalcola_magazzino_dopo)
servizio_lista.imposta_checkpointer(getattr(app.state, "checkpointer_di_test", InMemorySaver()))

mount_ui(
    fastapi_app,
    storage_secret="solo-per-i-test",
    accedi=accedi_finto,
    session_factory=session_factory,
    storage=storage,
    # Lo Storage finto dei volantini dei test `integration`, se c'è; altrimenti uno vuoto.
    storage_volantini=getattr(app.state, "storage_volantini_di_test", None) or StorageFinto(),
    orologio=orologio,
    # I limiti di default, salvo i test che ne mettono altri in `app.state`.
    limiti=getattr(app.state, "limiti_di_test", LIMITI_DEFAULT),
    # Acceso, salvo i test del kill switch che mettono `False` in `app.state` prima di eseguirlo.
    caricamento_acceso=getattr(app.state, "caricamento_acceso_di_test", True),
    caricamento_volantini_acceso=getattr(app.state, "caricamento_volantini_acceso_di_test", True),
    bozze_aperte=bozze_aperte,
    matching_home=matching_home,
    volantini_home=volantini_home,
    formati_home=formati_home,
    servizio_lista=servizio_lista,
    # Nessun account demo, salvo i test della fascia che ne mettono uno in `app.state`.
    demo_user_id=getattr(app.state, "demo_user_id_di_test", None),
    # «Riprova» del matching vera, salvo i test che ne mettono una finta in `app.state`.
    riprova_matching=getattr(app.state, "riprova_matching_di_test", None),
    lavori_demo=lavori_demo,
    # La chat: nessun provider («Chat non configurata»), salvo i test che mettono in
    # `app.state.chat_di_test` un provider e un incorporatore finti.
    provider_chat=getattr(app.state, "chat_di_test", (None, None))[0],
    incorporatore=getattr(app.state, "chat_di_test", (None, None))[1],
    # Valori finti della pagina `/privacy`, salvo i test che li mettono in `app.state`.
    privacy_titolare=getattr(app.state, "privacy_titolare_di_test", None),
    privacy_contatto=getattr(app.state, "privacy_contatto_di_test", None),
    # Connettore MCP spento, salvo i test che ne mettono uno in `app.state`.
    connettore_mcp=getattr(app.state, "connettore_di_test", None),
    archivio_sessioni=archivio,
)


@ui.page("/altra")
def altra() -> None:
    ui.label("Un'altra pagina protetta").mark("pagina-altra")


@ui.page("/con-gestore")
def con_gestore() -> None:
    """Una pagina con la cornice e un gestore: conta quante volte è partito."""
    user_id = utente_corrente_id()
    assert user_id is not None
    cornice(user_id)
    app.state.gestore_di_test = 0

    def gestore() -> None:
        app.state.gestore_di_test += 1

    ui.button("Premi", on_click=gestore).mark("premi")
