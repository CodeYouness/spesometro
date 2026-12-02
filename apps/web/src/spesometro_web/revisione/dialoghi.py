"""Dialoghi delle azioni della coda di revisione (ticket 14–16).

Ogni dialogo nasce chiuso accanto al suo pulsante e scrive solo col suo pulsante di conferma:
si chiude anche con un mousedown fuori (Quasar 2.35), e chiuderlo così vale come «Annulla».
Le scritture passano da `spesometro_db.revisione` con l'utente della sessione
(`ContestoRevisione`), mai dall'URL; dopo una scrittura `aggiorna` ridisegna l'elenco.

Selettori per i test (`<id>` è l'id dell'elemento in revisione):
cambia prodotto: `cambia-prodotto-<id>` (pulsante), `dialogo-cambia-prodotto-<id>`,
`cerca-prodotto-<id>` (campo), `cerca-<id>`, `scegli-prodotto-<product_id>`,
`prodotto-scelto-<id>`, `conferma-cambio-<id>`, `annulla-cambio-<id>`.
cambia gruppo: `cambia-gruppo-<id>` (pulsante), `dialogo-cambia-gruppo-<id>`,
`scegli-gruppo-<group_id>`, `gruppo-scelto-<id>`, `conferma-gruppo-<id>`; gruppo nuovo:
`nome-gruppo-<id>`, `categoria-gruppo-<id>`, `tipo-durata-<id>`, `durata-gruppo-<id>`,
`crea-gruppo-<id>`, `errore-gruppo-<id>`, `annulla-gruppo-<id>`.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from nicegui import ui
from spesometro_core import TipoDurata
from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.matching_modello import GruppoCandidato
from spesometro_db.catalogo import gruppi_dell_utente
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    CampoNonValido,
    ProdottoInRevisione,
    ProdottoTrovato,
    cambia_gruppo,
    cambia_prodotto,
    cerca_prodotti,
    gruppi_proponibili,
    leggi_gruppo_nuovo,
    sposta_in_gruppo_nuovo,
)

NOMI_TIPO_DURATA = {
    TipoDurata.DURATA_STIMATA: "Durata stimata",
    TipoDurata.SCADENZA_REALE: "Scadenza reale",
    TipoDurata.NON_DEPERIBILE: "Non deperibile",
}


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


def pulsante_cambia_gruppo(prodotto: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """«Cambia gruppo»: sposta il prodotto in un altro gruppo dell'utente o in uno nuovo.

    Si propongono solo i gruppi con la stessa `unità_base` del prodotto (`gruppi_proponibili`).
    Il gruppo nuovo prende `tipo_durata` e durata tipica dalla categoria scelta, che l'utente
    può cambiare; un campo non valido blocca con il suo messaggio e il dialogo resta aperto.
    """
    scelto: list[GruppoCandidato] = []

    async def carica() -> None:
        async with contesto.session_factory() as session:
            gruppi = await gruppi_dell_utente(session, user_id=contesto.user_id)
        esistenti.clear()
        with esistenti:
            proponibili = gruppi_proponibili(gruppi, prodotto)
            if not proponibili:
                ui.label("Nessun altro gruppo con la stessa unità.")
            for gruppo in proponibili:
                _pulsante_scelta(gruppo)

    def _pulsante_scelta(gruppo: GruppoCandidato) -> None:
        def scegli() -> None:
            scelto[:] = [gruppo]
            etichetta.text = f"Scelto: {gruppo.nome}"
            conferma.enable()

        ui.button(gruppo.nome, on_click=scegli).props("flat no-caps").mark(
            f"scegli-gruppo-{gruppo.id}"
        )

    async def apri() -> None:
        dialogo.open()
        await carica()

    async def sposta() -> None:
        # Nessun `except`: un errore lo gestisce NiceGUI; `CancelledError` si propaga.
        if not scelto:
            return
        dialogo.close()
        async with contesto.session_factory() as session, session.begin():
            await cambia_gruppo(
                session, user_id=contesto.user_id, product_id=prodotto.id, group_id=scelto[0].id
            )
        await contesto.aggiorna()

    def categoria_scelta() -> None:
        """La categoria propone il suo tipo di durata e la sua durata tipica."""
        if categoria.value not in {c.value for c in Categoria}:
            return
        di_default = CATEGORIE[Categoria(categoria.value)]
        tipo_durata.value = di_default.tipo_durata.value
        durata.value = (
            "" if di_default.durata_tipica_giorni is None else str(di_default.durata_tipica_giorni)
        )

    async def crea() -> None:
        letto = leggi_gruppo_nuovo(
            nome.value,
            categoria.value or "",
            tipo_durata=tipo_durata.value or "",
            durata=durata.value,
        )
        if isinstance(letto, CampoNonValido):
            errore.text = letto.messaggio
            errore.visible = True
            return
        dialogo.close()
        async with contesto.session_factory() as session, session.begin():
            await sposta_in_gruppo_nuovo(
                session, user_id=contesto.user_id, product_id=prodotto.id, gruppo=letto
            )
        await contesto.aggiorna()

    with ui.dialog().mark(f"dialogo-cambia-gruppo-{prodotto.id}") as dialogo, ui.card():
        ui.label(f"Il gruppo di «{prodotto.nome}»").classes("text-bold")
        ui.label(f"Ora: {prodotto.nome_gruppo or 'nessuno'}")
        esistenti = ui.column()
        etichetta = ui.label("Nessun gruppo scelto").mark(f"gruppo-scelto-{prodotto.id}")
        conferma = ui.button("Sposta nel gruppo", on_click=sposta).mark(
            f"conferma-gruppo-{prodotto.id}"
        )
        conferma.disable()
        ui.separator()
        ui.label("Oppure un gruppo nuovo").classes("text-bold")
        nome = ui.input("Nome del gruppo").mark(f"nome-gruppo-{prodotto.id}")
        categoria = ui.select(
            [c.value for c in Categoria], label="Categoria", on_change=categoria_scelta
        ).mark(f"categoria-gruppo-{prodotto.id}")
        with ui.row():
            tipo_durata = ui.select(
                {t.value: n for t, n in NOMI_TIPO_DURATA.items()}, label="Tipo di durata"
            ).mark(f"tipo-durata-{prodotto.id}")
            durata = ui.input("Durata tipica (giorni)").mark(f"durata-gruppo-{prodotto.id}")
        errore = ui.label().classes("text-negative").mark(f"errore-gruppo-{prodotto.id}")
        errore.visible = False
        with ui.row():
            ui.button("Annulla", on_click=dialogo.close).props("flat").mark(
                f"annulla-gruppo-{prodotto.id}"
            )
            ui.button("Crea e sposta", on_click=crea).mark(f"crea-gruppo-{prodotto.id}")
    ui.button("Cambia gruppo", on_click=apri).props("flat").mark(
        f"cambia-gruppo cambia-gruppo-{prodotto.id}"
    )
