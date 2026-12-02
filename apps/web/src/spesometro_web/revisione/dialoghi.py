"""Dialoghi delle azioni della coda di revisione (ticket 14–16).

Ogni dialogo nasce chiuso accanto al suo pulsante e scrive solo col suo pulsante di conferma:
si chiude anche con un mousedown fuori (Quasar 2.35), e chiuderlo così vale come «Annulla».
Le scritture passano da `spesometro_db.revisione` con l'utente della sessione
(`ContestoRevisione`), mai dall'URL; dopo una scrittura `aggiorna` ridisegna l'elenco.

Selettori per i test (`<id>` è l'id dell'elemento in revisione):
cambia prodotto: `cambia-prodotto-<id>` (pulsante), `dialogo-cambia-prodotto-<id>`,
`cerca-prodotto-<id>` (campo), `cerca-<id>`, `scegli-prodotto-<product_id>`,
`prodotto-scelto-<id>`, `conferma-cambio-<id>`, `annulla-cambio-<id>`.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from nicegui import ui
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    ProdottoTrovato,
    cambia_prodotto,
    cerca_prodotti,
)


@dataclass(frozen=True)
class ContestoRevisione:
    """Ciò che serve alle azioni su un elemento: database, utente della sessione e `aggiorna`,
    che rilegge e ridisegna l'elenco dopo una scrittura."""

    session_factory: FabbricaSessioni
    user_id: uuid.UUID
    aggiorna: Callable[[], Awaitable[None]]


def testo_prodotto_trovato(prodotto: ProdottoTrovato) -> str:
    """Come la ricerca mostra un prodotto del catalogo: nome, marca e gruppo."""
    marca = f" ({prodotto.marca})" if prodotto.marca else ""
    return f"{prodotto.nome}{marca} · gruppo: {prodotto.nome_gruppo or 'nessuno'}"


def pulsante_cambia_prodotto(elemento: AbbinamentoInRevisione, contesto: ContestoRevisione) -> None:
    """«Cambia prodotto»: cerca nel catalogo dell'utente, scegli, conferma.

    Il prodotto dell'abbinamento non si propone (sceglierlo non cambierebbe nulla). Senza una
    scelta la conferma resta disattivata.
    """
    scelto: list[ProdottoTrovato] = []

    async def cerca() -> None:
        async with contesto.session_factory() as session:
            trovati = await cerca_prodotti(session, user_id=contesto.user_id, testo=ricerca.value)
        risultati.clear()
        with risultati:
            for prodotto in trovati:
                if prodotto.id != elemento.product_id:
                    _pulsante_scelta(prodotto)

    def _pulsante_scelta(prodotto: ProdottoTrovato) -> None:
        def scegli() -> None:
            scelto[:] = [prodotto]
            etichetta.text = f"Scelto: {prodotto.nome}"
            conferma.enable()

        ui.button(testo_prodotto_trovato(prodotto), on_click=scegli).props("flat no-caps").mark(
            f"scegli-prodotto-{prodotto.id}"
        )

    async def apri() -> None:
        dialogo.open()
        await cerca()

    async def cambia() -> None:
        # Nessun `except`: un errore lo gestisce NiceGUI; `CancelledError` si propaga.
        if not scelto:
            return
        dialogo.close()
        async with contesto.session_factory() as session, session.begin():
            await cambia_prodotto(
                session, user_id=contesto.user_id, alias_id=elemento.id, product_id=scelto[0].id
            )
        await contesto.aggiorna()

    with ui.dialog().mark(f"dialogo-cambia-prodotto-{elemento.id}") as dialogo, ui.card():
        ui.label(f"Il prodotto giusto per «{elemento.testo_grezzo}»").classes("text-bold")
        with ui.row().classes("items-center"):
            ricerca = ui.input("Cerca nel catalogo").mark(f"cerca-prodotto-{elemento.id}")
            ricerca.on("keydown.enter", cerca)
            ui.button("Cerca", on_click=cerca).props("flat").mark(f"cerca-{elemento.id}")
        risultati = ui.column()
        etichetta = ui.label("Nessun prodotto scelto").mark(f"prodotto-scelto-{elemento.id}")
        with ui.row():
            ui.button("Annulla", on_click=dialogo.close).props("flat").mark(
                f"annulla-cambio-{elemento.id}"
            )
            conferma = ui.button("Cambia prodotto", on_click=cambia).mark(
                f"conferma-cambio-{elemento.id}"
            )
            conferma.disable()
    ui.button("Cambia prodotto", on_click=apri).props("flat").mark(
        f"cambia-prodotto cambia-prodotto-{elemento.id}"
    )
