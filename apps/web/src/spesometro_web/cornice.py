"""Cornice delle pagine autenticate (DESIGN.md, «Layout»; ADR 0032).

Ogni pagina autenticata chiama `cornice(user_id)` in cima, al livello della pagina (testata e piè
di pagina sono elementi di layout). Dentro:
- la testata: logotipo (alla home), su desktop le sezioni e «Carica scontrino», l'email e il
  menu (I tuoi scontrini, Volantini, I tuoi prezzi, Revisione, Preferenze, Assistenti
  collegati se il connettore è acceso, Icona sul telefono, Come funziona, Privacy, Esci);
- il piè di pagina: su desktop i link «Come funziona» e «Privacy», su telefono la barra fissa
  con Offerte, Lista, «Foto» (apre la fotocamera), Casa (magazzino) e Chat.
La voce attiva si ricava dal percorso della richiesta. Il login ha il suo link alla privacy,
senza cornice. I percorsi sono scritti qui per non importare le pagine (che importano la cornice);
un test controlla che coincidano con le costanti delle pagine.

Selettori: `link-home`, `link-offerte`, `link-lista`, `link-magazzino`, `link-volantini`,
`link-chat`, `link-prezzi`, `link-caricamento`, `email-utente`, `menu`, `link-revisione`,
`link-preferenze`, `link-collegamenti`, `link-scontrini`, `link-icona`, `link-privacy`,
`link-come-funziona`, `menu-come-funziona`, `esci`, `barra-<voce>`, `barra-foto` (con dentro
`barra-foto-input`), `caricamento-barra`.
"""

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nicegui import app, ui

from spesometro_web.controllo_sessioni import ControlloSessioni, StatoSessione
from spesometro_web.privacy.testi import PERCORSO_PRIVACY
from spesometro_web.schede import chiudi_schede
from spesometro_web.sessione import CHIAVE_EMAIL, sessione_presente

if TYPE_CHECKING:
    from spesometro_web.salvataggio.foto import Ricezione

HOME = "/"
OFFERTE = "/offerte"
LISTA = "/lista"
MAGAZZINO = "/magazzino"
VOLANTINI = "/volantini"
PREZZI = "/prezzi"
CHAT = "/chat"
CARICAMENTO = "/scontrini/carica"
REVISIONE = "/revisione"
PREFERENZE = "/preferenze"
COME_FUNZIONA = "/come-funziona"
COLLEGAMENTI = "/collegamenti"
SCONTRINI = "/scontrini"
ICONA = "/icona"

INTERVALLO_RICONTROLLO_S = 60.0
TESTO_USCITA_NON_RIUSCITA = "Non riesco a farti uscire ora: riprova tra poco."

_connettore_acceso = False
_ricevi: "Ricezione | None" = None  # `None`: caricamento spento
_controllo: ControlloSessioni | None = None


def imposta_controllo(controllo: ControlloSessioni) -> None:
    """Lo chiama `mount_ui`: serve a «Esci» e al ricontrollo delle pagine aperte (ADR 0042)."""
    global _controllo
    _controllo = controllo


def imposta_connettore(*, acceso: bool) -> None:
    """Lo chiama `mount_ui`: la voce «Assistenti collegati» c'è solo col connettore (ADR 0038)."""
    global _connettore_acceso
    _connettore_acceso = acceso


def imposta_caricamento(*, ricevi: "Ricezione", acceso: bool) -> None:
    """Lo chiama `mount_ui`: con il caricamento acceso «Foto» apre la fotocamera da ogni pagina;
    spento, è un link alla pagina di caricamento, che lo dice."""
    global _ricevi
    _ricevi = ricevi if acceso else None


@dataclass(frozen=True)
class Voce:
    testo: str
    percorso: str
    marker: str


VOCI_DESKTOP = (
    Voce("Offerte", OFFERTE, "link-offerte"),
    Voce("Lista", LISTA, "link-lista"),
    Voce("Magazzino", MAGAZZINO, "link-magazzino"),
    Voce("Volantini", VOLANTINI, "link-volantini"),
    Voce("Chat", CHAT, "link-chat"),
)
VOCI_TELEFONO = (
    Voce("Offerte", OFFERTE, "barra-offerte"),
    Voce("Lista", LISTA, "barra-lista"),
    Voce("Casa", MAGAZZINO, "barra-magazzino"),
    Voce("Chat", CHAT, "barra-chat"),
)

ICONA_FOTO = (
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" '
    'stroke-width="1.8" aria-hidden="true"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/>'
    '<circle cx="12" cy="13" r="3.5"/></svg>'
)


def voce_attiva(percorso: str, voce: str) -> bool:
    """La voce `voce` è quella della pagina `percorso`? `/volantini/…` accende «Volantini»."""
    if voce == HOME:
        return percorso == HOME
    return percorso == voce or percorso.startswith(voce + "/")


def _percorso_corrente() -> str:
    try:
        return ui.context.client.request.url.path
    except (AttributeError, RuntimeError):
        return ""


def _classi_voce(base: str, attiva: bool) -> str:
    return f"{base} sc-voce-attiva" if attiva else base


def _tasto_foto(user_id: uuid.UUID) -> ui.element:
    """«Foto» al centro della barra: un tocco e si apre la fotocamera (S6-2)."""
    if _ricevi is None:
        return (
            ui.link(target=CARICAMENTO)
            .props('aria-label="Fotografa uno scontrino"')
            .mark("barra-foto")
        )
    # Import qui: i tasti importano la pagina del `Job`, che importa la cornice.
    from spesometro_web.salvataggio.foto import ingresso_foto

    ingresso = ingresso_foto(
        user_id,
        ricevi=_ricevi,
        # Resta finché non si chiude: chi ha scattato può non guardare lo schermo.
        mostra=lambda messaggio: ui.notify(
            messaggio, type="negative", timeout=0, close_button="Chiudi", multi_line=True
        ),
        marker="caricamento-barra",
    )
    return ingresso.tasto_fotocamera(
        marker="barra-foto-input", etichetta="Fotografa uno scontrino"
    ).mark("barra-foto")


def piede_di_pagina(percorso: str, user_id: uuid.UUID) -> None:
    with ui.footer(fixed=False).classes("sc-barra-basso"):
        with ui.row().classes("sc-solo-desktop sc-piede w-full"):
            ui.link("Come funziona", COME_FUNZIONA).mark("link-come-funziona")
            ui.link("Privacy", PERCORSO_PRIVACY).mark("link-privacy")
        with (
            ui.element("nav").classes("sc-solo-telefono w-full").props('aria-label="Sezioni"'),
            ui.element("div").classes("sc-barra-basso-riga"),
        ):
            for voce in VOCI_TELEFONO[:2]:
                ui.link(voce.testo, voce.percorso).classes(
                    _classi_voce("sc-voce-basso", voce_attiva(percorso, voce.percorso))
                ).mark(voce.marker)
            with _tasto_foto(user_id).classes("sc-foto"):
                ui.html(ICONA_FOTO, sanitize=False)
            for voce in VOCI_TELEFONO[2:]:
                ui.link(voce.testo, voce.percorso).classes(
                    _classi_voce("sc-voce-basso", voce_attiva(percorso, voce.percorso))
                ).mark(voce.marker)


def testata(percorso: str, user_id: uuid.UUID) -> None:
    async def esci() -> None:
        # Prima l'archivio: se la riga restasse, la pagina dopo riaprirebbe la sessione.
        id_sessione = app.storage.browser["id"]
        if _controllo is not None and not await _controllo.elimina(id_sessione):
            ui.notify(TESTO_USCITA_NON_RIUSCITA, type="negative")
            return
        app.storage.user.clear()
        chiudi_schede(id_sessione)  # questa e le altre dello stesso browser, verso il login

    with (
        ui.header(fixed=False).classes("sc-testata column no-wrap q-pa-none"),
        ui.element("div").classes("sc-testata-riga"),
    ):
        ui.link("SPESOMETRO", HOME).classes("sc-logotipo").mark("link-home")
        with ui.element("nav").classes("sc-voci sc-solo-desktop").props('aria-label="Sezioni"'):
            for voce in VOCI_DESKTOP:
                ui.link(voce.testo, voce.percorso).classes(
                    _classi_voce("sc-voce", voce_attiva(percorso, voce.percorso))
                ).mark(voce.marker)
        ui.space().classes("sc-solo-telefono")
        ui.link("Carica scontrino", CARICAMENTO).classes("sc-bottone-nero sc-solo-desktop").mark(
            "link-caricamento"
        )
        with (
            ui.button(icon="menu")
            .props('flat round dense aria-label="Altro" color="dark"')
            .mark("menu"),
            ui.menu().props('anchor="bottom right" self="top right" square'),
        ):
            ui.label(app.storage.user.get(CHIAVE_EMAIL, "")).classes(
                "sc-etichetta q-px-md q-pt-sm q-pb-xs"
            ).mark("email-utente")
            ui.separator()
            for testo, destinazione, marker in (
                ("I tuoi scontrini", SCONTRINI, "link-scontrini"),
                ("Volantini", VOLANTINI, "menu-volantini"),
                ("I tuoi prezzi", PREZZI, "link-prezzi"),
                ("Revisione", REVISIONE, "link-revisione"),
                ("Preferenze", PREFERENZE, "link-preferenze"),
                *(
                    [("Assistenti collegati", COLLEGAMENTI, "link-collegamenti")]
                    if _connettore_acceso
                    else []
                ),
                ("Icona sul telefono", ICONA, "link-icona"),
                ("Come funziona", COME_FUNZIONA, "menu-come-funziona"),
                ("Privacy", PERCORSO_PRIVACY, "menu-privacy"),
            ):
                ui.link(testo, destinazione).classes("sc-voce-menu").mark(marker)
            ui.separator()
            ui.menu_item("Esci", esci).mark("esci")


def _ricontrolla_la_sessione() -> None:
    """Una pagina aperta non passa dal middleware: ogni minuto chiede se la sessione vale ancora,
    e se no chiude tutte le schede. Prima lo storage, che non costa nulla, poi il controllo in
    memoria. Non crea elementi e non parte subito: la pagina può essere ancora in costruzione."""
    controllo = _controllo
    if controllo is None:
        return
    id_sessione = app.storage.browser["id"]

    async def ricontrolla() -> None:
        sessione = app.storage.user
        if not sessione_presente(sessione):
            chiudi_schede(id_sessione)
            return
        stato = await controllo.stato(id_sessione)
        if stato is StatoSessione.CHIUSA:
            await controllo.chiudi(id_sessione, sessione)
        # Database non raggiungibile: la scheda resta com'è, con ciò che la persona stava scrivendo.

    ui.timer(INTERVALLO_RICONTROLLO_S, ricontrolla, immediate=False).mark("ricontrollo-sessione")


def cornice(user_id: uuid.UUID) -> None:
    """Testata e piè di pagina della pagina corrente (voce attiva dal percorso), e il ricontrollo
    della sessione."""
    percorso = _percorso_corrente()
    testata(percorso, user_id)
    piede_di_pagina(percorso, user_id)
    _ricontrolla_la_sessione()
