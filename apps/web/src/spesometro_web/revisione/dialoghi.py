"""Dialoghi delle azioni della coda di revisione (ticket 14–16).

Ogni dialogo nasce chiuso accanto al suo pulsante e scrive solo col suo pulsante di conferma:
si chiude anche con un mousedown fuori (Quasar 2.35), e chiuderlo così vale come «Annulla».
Le scritture passano da `spesometro_db.revisione` con l'utente della sessione
(`ContestoRevisione`), mai dall'URL; dopo una scrittura `dopo_la_scrittura` ricalcola il
magazzino, se l'azione è riuscita, e ridisegna l'elenco.

Selettori per i test (`<id>` è l'id dell'elemento in revisione):
cambia prodotto: `cambia-prodotto-<id>` (pulsante), `dialogo-cambia-prodotto-<id>`,
`cerca-prodotto-<id>` (campo), `cerca-<id>`, `scegli-prodotto-<product_id>`,
`prodotto-scelto-<id>`, `conferma-cambio-<id>`, `errore-cambio-<id>`, `annulla-cambio-<id>`.
cambia gruppo: `cambia-gruppo-<id>` (pulsante), `dialogo-cambia-gruppo-<id>`,
`scegli-gruppo-<group_id>`, `gruppo-scelto-<id>`, `conferma-gruppo-<id>`; gruppo nuovo:
`nome-gruppo-<id>`, `categoria-gruppo-<id>`, `tipo-durata-<id>`, `durata-gruppo-<id>`,
`crea-gruppo-<id>`, `errore-gruppo-<id>`, `annulla-gruppo-<id>`.
correggi: `correggi-<id>` (pulsante), `dialogo-correggi-<id>`, `correggi-nome-<id>`,
`correggi-marca-<id>`, `correggi-vendita-<id>`, `correggi-pezzi-<id>`,
`correggi-quantita-<id>`, `correggi-unita-<id>`, `correggi-attributi-<id>`,
`attributi-verificati-<id>` (spunta), `salva-correzione-<id>`, `errore-correzione-<id>`,
`annulla-correzione-<id>`.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from nicegui import ui
from spesometro_core import Attributo, TipoDurata, UnitaDiVendita
from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.matching_modello import GruppoCandidato
from spesometro_db.catalogo import gruppi_dell_utente
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import (
    UNITA_FORMATO,
    AbbinamentoInRevisione,
    CampiCorrezione,
    CampoNonValido,
    ProdottoInRevisione,
    ProdottoTrovato,
    cambia_gruppo,
    cambia_prodotto,
    cerca_prodotti,
    correggi_prodotto,
    gruppi_proponibili,
    leggi_correzione,
    leggi_gruppo_nuovo,
    sposta_in_gruppo_nuovo,
)

from spesometro_web.guardrail import controllo_spesa
from spesometro_web.orologio import Orologio

NOMI_TIPO_DURATA = {
    TipoDurata.DURATA_STIMATA: "Durata stimata",
    TipoDurata.SCADENZA_REALE: "Scadenza reale",
    TipoDurata.NON_DEPERIBILE: "Non deperibile",
}

NOMI_VENDITA = {UnitaDiVendita.PEZZO: "A pezzo", UnitaDiVendita.PESO_VARIABILE: "A peso variabile"}


@dataclass(frozen=True)
class ContestoRevisione:
    """Ciò che serve alle azioni su un elemento: database, utente della sessione, `aggiorna`,
    che rilegge e ridisegna l'elenco dopo una scrittura, e `ricalcola`, il ricalcolo del
    magazzino dell'utente (`spesometro_web.ricalcolo`) dopo le azioni che possono cambiare
    prodotto, gruppo o formato delle righe."""

    session_factory: FabbricaSessioni
    user_id: uuid.UUID
    aggiorna: Callable[[], Awaitable[None]]
    ricalcola: Callable[[], Awaitable[bool]]
    orologio: Orologio

    async def dopo_la_scrittura(self, *, cambia_gli_acquisti: bool) -> None:
        """Dopo il commit di un'azione: il ricalcolo del magazzino, in una transazione sua, se
        l'azione è riuscita e può aver cambiato gli acquisti, poi l'elenco ridisegnato. Un
        ricalcolo fallito non si mostra (è nei log): la pagina si ridisegna come sempre."""
        if cambia_gli_acquisti:
            await self.ricalcola()
        await self.aggiorna()


def testo_prodotto_trovato(prodotto: ProdottoTrovato) -> str:
    """Come la ricerca mostra un prodotto del catalogo: nome, marca e gruppo."""
    marca = f" ({prodotto.marca})" if prodotto.marca else ""
    return f"{prodotto.nome}{marca} · gruppo: {prodotto.nome_gruppo or 'nessuno'}"


def pulsante_cambia_prodotto(elemento: AbbinamentoInRevisione, contesto: ContestoRevisione) -> None:
    """«Cambia prodotto»: cerca nel catalogo dell'utente, scegli, conferma.

    Il prodotto dell'abbinamento non si propone (sceglierlo non cambierebbe nulla). Senza una
    scelta la conferma resta disattivata. Un prodotto incompatibile per peso con le righe da
    spostare blocca con il suo messaggio e il dialogo resta aperto.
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
        async with contesto.session_factory() as session, session.begin():
            esito = await cambia_prodotto(
                session, user_id=contesto.user_id, alias_id=elemento.id, product_id=scelto[0].id
            )
        if isinstance(esito, CampoNonValido):
            errore.text = esito.messaggio
            errore.visible = True
            return
        dialogo.close()
        await contesto.dopo_la_scrittura(cambia_gli_acquisti=esito)

    with ui.dialog().mark(f"dialogo-cambia-prodotto-{elemento.id}") as dialogo, ui.card():
        ui.label(f"Il prodotto giusto per «{elemento.testo_grezzo}»").classes("text-bold")
        with ui.row().classes("items-center"):
            ricerca = ui.input("Cerca nel catalogo").mark(f"cerca-prodotto-{elemento.id}")
            ricerca.on("keydown.enter", cerca)
            ui.button("Cerca", on_click=cerca).props("flat").mark(f"cerca-{elemento.id}")
        risultati = ui.column()
        etichetta = ui.label("Nessun prodotto scelto").mark(f"prodotto-scelto-{elemento.id}")
        errore = ui.label().classes("text-negative").mark(f"errore-cambio-{elemento.id}")
        errore.visible = False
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
            spostato = await cambia_gruppo(
                session,
                user_id=contesto.user_id,
                product_id=prodotto.id,
                group_id=scelto[0].id,
                controllo=controllo_spesa(contesto.user_id, contesto.orologio()),
            )
        await contesto.dopo_la_scrittura(cambia_gli_acquisti=spostato)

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
            nuovo = await sposta_in_gruppo_nuovo(
                session,
                user_id=contesto.user_id,
                product_id=prodotto.id,
                gruppo=letto,
                controllo=controllo_spesa(contesto.user_id, contesto.orologio()),
            )
        await contesto.dopo_la_scrittura(cambia_gli_acquisti=nuovo is not None)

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


def campi_iniziali(prodotto: ProdottoInRevisione) -> CampiCorrezione:
    """I campi del dialogo «Correggi» riempiti con ciò che il prodotto ha ora (proposto dal
    modello o già rivisto). Il formato com'è stampato, con la virgola; un'unità che non è tra
    quelle del formato si lascia da scegliere. La spunta «attributi verificati» parte vuota."""
    quantita = prodotto.dimensione_originale_quantita
    unita = (prodotto.dimensione_originale_unita or "").lower()
    return CampiCorrezione(
        nome=prodotto.nome,
        marca=prodotto.marca or "",
        unita_di_vendita=prodotto.unita_di_vendita,
        pezzi="",
        quantita="" if quantita is None else format(quantita.normalize(), "f").replace(".", ","),
        unita=unita if unita in UNITA_FORMATO else "",
        attributi=prodotto.attributi,
        attributi_verificati=False,
    )


def pulsante_correggi(prodotto: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """«Correggi» nome, marca, formato e attributi; vale per i prodotti in coda e per quelli
    con gli attributi da verificare.

    La correzione rende il prodotto `rivisto` e il formato affidabile; gli attributi diventano
    verificati solo con la spunta «attributi verificati» (ADR 0021 punto 10). Un campo non
    valido, o un formato incompatibile con il gruppo, blocca con il suo messaggio e il dialogo
    resta aperto con i campi come li ha lasciati l'utente.
    """
    iniziali = campi_iniziali(prodotto)
    id_ = prodotto.id

    def blocca(messaggio: str) -> None:
        errore.text = messaggio
        errore.visible = True

    async def salva() -> None:
        # Nessun `except`: un errore lo gestisce NiceGUI; `CancelledError` si propaga.
        letta = leggi_correzione(
            CampiCorrezione(
                nome=nome.value,
                marca=marca.value,
                unita_di_vendita=vendita.value or "",
                pezzi=pezzi.value,
                quantita=quantita.value,
                unita=unita.value or "",
                attributi=tuple(attributi.value or ()),
                attributi_verificati=bool(verificati.value),
            )
        )
        if isinstance(letta, CampoNonValido):
            blocca(letta.messaggio)
            return
        async with contesto.session_factory() as session, session.begin():
            esito = await correggi_prodotto(
                session, user_id=contesto.user_id, product_id=id_, correzione=letta
            )
        if isinstance(esito, CampoNonValido):
            blocca(esito.messaggio)
            return
        dialogo.close()
        await contesto.dopo_la_scrittura(cambia_gli_acquisti=esito)

    with ui.dialog().mark(f"dialogo-correggi-{id_}") as dialogo, ui.card():
        ui.label("Correggi il prodotto").classes("text-bold")
        nome = ui.input("Nome", value=iniziali.nome).mark(f"correggi-nome-{id_}")
        marca = ui.input("Marca", value=iniziali.marca).mark(f"correggi-marca-{id_}")
        vendita = ui.select(
            {u.value: n for u, n in NOMI_VENDITA.items()},
            label="Vendita",
            value=iniziali.unita_di_vendita,
        ).mark(f"correggi-vendita-{id_}")
        with ui.row().bind_visibility_from(
            vendita, "value", backward=lambda v: v != UnitaDiVendita.PESO_VARIABILE.value
        ):
            pezzi = ui.input("Pezzi (multipack)", value=iniziali.pezzi).mark(
                f"correggi-pezzi-{id_}"
            )
            quantita = ui.input("Quantità", value=iniziali.quantita).mark(
                f"correggi-quantita-{id_}"
            )
            unita = ui.select(
                list(UNITA_FORMATO), label="Unità", value=iniziali.unita or None
            ).mark(f"correggi-unita-{id_}")
        attributi = ui.select(
            [a.value for a in Attributo],
            label="Attributi",
            value=list(iniziali.attributi),
            multiple=True,
        ).mark(f"correggi-attributi-{id_}")
        verificati = ui.checkbox("Attributi verificati").mark(f"attributi-verificati-{id_}")
        errore = ui.label().classes("text-negative").mark(f"errore-correzione-{id_}")
        errore.visible = False
        with ui.row():
            ui.button("Annulla", on_click=dialogo.close).props("flat").mark(
                f"annulla-correzione-{id_}"
            )
            ui.button("Salva", on_click=salva).mark(f"salva-correzione-{id_}")
    ui.button("Correggi", on_click=dialogo.open).props(
        "flat dense no-caps color=secondary"
    ).classes("sc-link-azione").mark(f"correggi correggi-{id_}")
