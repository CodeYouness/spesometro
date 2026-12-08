"""Componenti «Scaffale» (DESIGN.md, «Components»): etichette, verdetto, tacche, carta.

Ogni componente crea elementi NiceGUI nel contenitore corrente e li restituisce, così le pagine
ci attaccano i propri selettori (`.mark`) come prima. Le classi `sc-*` stanno in
`static/scaffale.css`.
"""

from collections.abc import Callable
from typing import Any

from nicegui import ui
from spesometro_core.verdetto import Verdetto

from spesometro_web.stile.verdetto import Segno, forma_verdetto, tacche


def etichetta(testo: str) -> ui.label:
    """Etichetta mono maiuscola (11 px): catena, validità, fonte, intestazioni di colonna."""
    return ui.label(testo).classes("sc-etichetta")


def macchina(testo: str) -> ui.label:
    """Etichetta tratteggiata dei dati decisi dalla macchina e non rivisti. Mai un'azione."""
    return ui.label(testo).classes("sc-macchina")


def segno(valore: Segno) -> None:
    if valore is not Segno.NESSUNO:
        ui.element("span").classes(f"sc-segno sc-segno-{valore.value}").props('aria-hidden="true"')


def verdetto(valore: Verdetto) -> ui.element:
    """Il verdetto come etichetta: parola + segno + forma (`sc-verdetto-<variante>`)."""
    forma = forma_verdetto(valore)
    with ui.element("span").classes(
        f"sc-verdetto sc-verdetto-{forma.variante.value}"
    ) as contenitore:
        segno(forma.segno)
        ui.label(forma.parola)
        if forma.scarto:
            ui.label(forma.scarto)
    return contenitore


def link_azione(testo: str, on_click: Callable[..., Any]) -> ui.button:
    """Azione secondaria: un link blu (DESIGN.md, «Bottoni»), mai un badge."""
    return (
        ui.button(testo, on_click=on_click)
        .props("flat dense no-caps color=secondary")
        .classes("sc-link-azione")
    )


def bottone_primario(testo: str, on_click: Callable[..., Any]) -> ui.button:
    """L'azione principale della schermata: nero pieno."""
    return ui.button(testo, on_click=on_click).props("unelevated no-caps color=primary")


def confidenza(livello: str, testo: str | None = None) -> ui.label:
    """Tre tacche (piene quante la confidenza) con la parola accanto: «▮▮▯ media». Restituisce
    l'etichetta del testo (`testo`, o la parola), su cui le pagine mettono il selettore."""
    piene = tacche(livello)
    with ui.element("span").classes("inline-flex items-center"):
        with ui.element("span").classes("sc-tacche").props('aria-hidden="true"'):
            for i in range(3):
                ui.element("span").classes("sc-tacca" + (" sc-tacca-piena" if i < piene else ""))
        parola = ui.label(testo or livello).classes("sc-mono")
    return parola


def titolo(testo: str) -> ui.label:
    """Titolo della pagina (h1, Archivo stretto)."""
    elemento = ui.label(testo).classes("sc-titolo")
    elemento.tag = "h1"
    return elemento


def titolo_sezione(testo: str) -> ui.label:
    elemento = ui.label(testo).classes("sc-titolo-sezione")
    elemento.tag = "h2"
    return elemento


def legenda() -> ui.element:
    """«Come si legge»: i quattro verdetti, il tratteggio e il blu (DESIGN.md, «Overview»)."""
    voci = (
        ("conviene", "conviene: −10% o meglio rispetto a quanto paghi tu"),
        ("norma", "nella norma"),
        ("non-conviene", "non conviene"),
        ("storico", "tratteggio: deciso dalla macchina, non rivisto"),
        ("persona", "blu: confermato da te"),
    )
    with ui.column().classes("sc-carta w-full gap-2 q-pa-md").mark("legenda") as contenitore:
        etichetta("Come si legge")
        for variante, testo in voci:
            with ui.row().classes("items-center no-wrap gap-3"):
                ui.element("span").classes(f"sc-campione sc-campione-{variante}").props(
                    'aria-hidden="true"'
                )
                ui.label(testo).classes("text-sm")
    return contenitore
