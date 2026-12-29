"""UI NiceGUI di Spesometro."""

import uuid

from fastapi import FastAPI
from nicegui import app as nicegui_app
from nicegui import ui
from spesometro_core.guardrail import Limiti
from spesometro_core.provider.chat import Incorporatore, ProviderChat
from spesometro_db.coda import FabbricaSessioni

from spesometro_web import (
    chat,
    come_funziona,
    connettore,
    icona,
    lista,
    magazzino,
    preferenze,
    prezzi,
    privacy,
    revisione,
    salvataggio,
    volantini,
)
from spesometro_web.archivio_sessioni import ArchivioPostgres, ArchivioSessioni
from spesometro_web.come_funziona.testi import ModelliInUso
from spesometro_web.connettore import Connettore
from spesometro_web.connettore.server import monta_spento
from spesometro_web.controllo_sessioni import ControlloSessioni
from spesometro_web.cornice import (
    imposta_caricamento,
    imposta_connettore,
    imposta_controllo,
)
from spesometro_web.demo import LetturaLavori, imposta_account_demo
from spesometro_web.guardrail import imposta_limiti, lettura_lavori_di_oggi
from spesometro_web.inesistente import registra_404
from spesometro_web.intestazioni import IntestazioniSicure
from spesometro_web.limiti_file import posti_di_caricamento
from spesometro_web.lista import ServizioLista
from spesometro_web.matching.riprova import (
    FunzioneRiprova,
    LetturaMatchingHome,
    funzione_riprova,
    lettura_matching_home,
)
from spesometro_web.middleware import AuthMiddleware
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.pagine import FunzioneAccesso, registra_pagine
from spesometro_web.revisione.formati_home import FormatiHome
from spesometro_web.revisione.formati_home import formati_home as formati_home_vera
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.foto import ricezione
from spesometro_web.salvataggio.letture import LetturaBozzeAperte, lettura_bozze_aperte
from spesometro_web.sessione import DURATA_SESSIONE, cookie_di_sessione
from spesometro_web.stile import applica_tema
from spesometro_web.storage import Storage
from spesometro_web.volantini.home import LetturaVolantiniHome, lettura_volantini_home

__all__ = ["Connettore", "ModelliInUso", "ServizioLista", "crea_worker", "mount_ui"]

# Mentre si scatta, il telefono può sospendere la pagina e chiudere il collegamento. Coi 3 secondi
# di NiceGUI al ritorno la pagina non esiste più sul server e la foto va persa (ADR 0045).
ATTESA_RICOLLEGAMENTO_S = 60.0


def mount_ui(
    app: FastAPI,
    *,
    storage_secret: str,
    accedi: FunzioneAccesso,
    session_factory: FabbricaSessioni,
    storage: Storage,
    storage_volantini: Storage,
    limiti: Limiti,
    orologio: Orologio = orologio_utc,
    caricamento_acceso: bool = True,
    caricamento_volantini_acceso: bool = True,
    bozze_aperte: LetturaBozzeAperte | None = None,
    matching_home: LetturaMatchingHome | None = None,
    riprova_matching: FunzioneRiprova | None = None,
    volantini_home: LetturaVolantiniHome | None = None,
    formati_home: FormatiHome | None = None,
    servizio_lista: ServizioLista | None = None,
    demo_user_id: uuid.UUID | None = None,
    lavori_demo: LetturaLavori | None = None,
    provider_chat: ProviderChat | None = None,
    incorporatore: Incorporatore | None = None,
    privacy_titolare: str | None = None,
    privacy_contatto: str | None = None,
    modelli: ModelliInUso | None = None,
    connettore_mcp: Connettore | None = None,
    archivio_sessioni: ArchivioSessioni | None = None,
    solo_https: bool = False,
    catalogo_user_id: uuid.UUID | None = None,
) -> None:
    """Monta la UI sull'app FastAPI: un solo processo, un solo worker (SPEC §7).

    `session_factory` è quella dell'unico engine dell'app; `storage` il client del bucket degli
    scontrini e `storage_volantini` quello dei volantini; `caricamento_acceso` e
    `caricamento_volantini_acceso` i kill switch dei due upload (`CARICAMENTO_SCONTRINI`,
    `CARICAMENTO_VOLANTINI`).
    `bozze_aperte` è la lettura dell'elenco nella home: di default quella vera dal database con
    `session_factory`; i test senza database ne passano una finta. Lo stesso per `matching_home`,
    i contatori del matching nella home, e per `volantini_home`, i volantini aperti e «le offerte
    che ti riguardano», e per `formati_home`, la scheda «Mi confermi il formato?».
    `demo_user_id` è l'account demo (`DEMO_USER_ID`): le sue pagine mostrano
    la fascia «storico sintetico» con i lavori di oggi (`lavori_demo`: di default la lettura
    vera dal database). `servizio_lista` è il grafo della lista: il checkpointer
    glielo imposta il `lifespan`; senza, uno nuovo senza checkpointer e `/lista` dice
    «non disponibile». `provider_chat` e `incorporatore` sono quelli della chat (Mistral, ADR
    0031): senza provider `/chat` dice «Chat non configurata»; senza incorporatore la chat non
    cerca nei volantini. `privacy_titolare` e `privacy_contatto` vanno nella pagina
    pubblica `/privacy` (`PRIVACY_TITOLARE`, `PRIVACY_CONTATTO`). `modelli`: quelli
    configurati, nominati in `/come-funziona`; senza, la pagina resta generica.
    `connettore_mcp` (ADR 0038): se c'è, i suoi percorsi si registrano qui, prima di NiceGUI, e
    `/collegamenti` spiega come usarlo; chi crea l'app ne tiene aperto `acceso`. Senza, quei
    percorsi danno 404 e il menu non ne parla. `archivio_sessioni` (ADR 0042) tiene le sessioni
    aperte oltre il container: di default su Postgres. `solo_https` (in produzione): il cookie di
    sessione non viaggia mai in chiaro ed è legato all'host, e le risposte portano HSTS.
    `limiti` (ADR 0030) vale per ogni ingresso e per il worker, senza default;
    `catalogo_user_id` è l'account del catalogo comune, con la sua quota di pagine.
    """
    imposta_limiti(limiti, catalogo_user_id=catalogo_user_id)
    imposta_account_demo(
        demo_user_id, lavori_demo or lettura_lavori_di_oggi(session_factory, orologio)
    )
    # Uno solo per middleware, pagine e login: gli esiti in memoria valgono per tutti.
    controllo = ControlloSessioni(
        archivio_sessioni or ArchivioPostgres(session_factory, orologio), orologio
    )
    imposta_controllo(controllo)
    applica_tema()
    registra_pagine(
        accedi=accedi,
        orologio=orologio,
        controllo=controllo,
        bozze_aperte=bozze_aperte or lettura_bozze_aperte(session_factory),
        matching_home=matching_home or lettura_matching_home(session_factory),
        riprova_matching=riprova_matching or funzione_riprova(session_factory, orologio),
        volantini_home=volantini_home or lettura_volantini_home(session_factory, orologio),
        formati_home=formati_home or formati_home_vera(session_factory, orologio),
    )
    posti = posti_di_caricamento()  # uno solo, per le due pagine di caricamento
    ricevi = ricezione(
        session_factory=session_factory, storage=storage, orologio=orologio, posti=posti
    )
    imposta_caricamento(ricevi=ricevi, acceso=caricamento_acceso)
    salvataggio.registra_pagine(
        session_factory=session_factory,
        storage=storage,
        orologio=orologio,
        ricevi=ricevi,
        caricamento_acceso=caricamento_acceso,
    )
    volantini.registra_pagine(
        session_factory=session_factory,
        storage=storage_volantini,
        orologio=orologio,
        posti=posti,
        caricamento_acceso=caricamento_volantini_acceso,
    )
    revisione.registra_pagine(session_factory=session_factory, orologio=orologio)
    magazzino.registra_pagine(session_factory=session_factory, orologio=orologio)
    prezzi.registra_pagine(session_factory=session_factory, orologio=orologio)
    lista.registra_pagine(
        servizio=servizio_lista
        or ServizioLista(session_factory=session_factory, ricalcolo=ricalcola_magazzino_dopo),
        orologio=orologio,
    )
    preferenze.registra_pagine(session_factory=session_factory, orologio=orologio)
    chat.registra_pagine(
        session_factory=session_factory,
        orologio=orologio,
        provider=provider_chat,
        incorporatore=incorporatore,
    )
    icona.registra()
    privacy.registra(titolare=privacy_titolare, contatto=privacy_contatto)
    come_funziona.registra(modelli=modelli, limiti=limiti)
    connettore.registra_pagine(session_factory=session_factory, connettore=connettore_mcp)
    imposta_connettore(acceso=connettore_mcp is not None)
    if connettore_mcp is None:
        monta_spento(app)
    else:
        connettore_mcp.monta(app)
    # Prima di `run_with`: così SessionMiddleware di NiceGUI è più esterno e
    # `app.storage.user` funziona dentro il middleware.
    cookie = cookie_di_sessione(solo_https=solo_https)
    nicegui_app.add_middleware(
        AuthMiddleware, orologio=orologio, controllo=controllo, cookie=cookie
    )
    app.add_middleware(IntestazioniSicure, solo_https=solo_https)  # su tutto, non solo la UI
    registra_404(nicegui_app)
    ui.run_with(
        app,
        mount_path="/",
        storage_secret=storage_secret,
        session_middleware_kwargs={
            "max_age": int(DURATA_SESSIONE.total_seconds()),
            "https_only": solo_https,
            "session_cookie": cookie,
        },
        title="Spesometro",
        language="it",
        reconnect_timeout=ATTESA_RICOLLEGAMENTO_S,
    )
