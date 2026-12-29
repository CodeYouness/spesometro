"""Pagina `/preferenze`: le preferenze della lista ottimizzata (ADR 0026, spec
`lista-ottimizzata`, ticket 07).

Catena abituale (vuota = dedotta dagli scontrini, e la pagina dice quale), carte fedeltà, soglia
di viaggio, numero massimo di negozi (1–3), sconto minimo e budget della scorta extra, con
«Salva» validato (`testi.valida`); poi le esclusioni alimentari, aggiungi e togli. Utente dalla
sessione, mai dall'URL. Col database giù un messaggio, non un errore.

Selettori per i test: `preferenze` (modulo), `preferenze-non-disponibile`, `catena-abituale`,
`catena-dedotta`, `carte-fedelta`, `soglia`, `max-negozi`, `sconto-minimo`, `budget`, `salva`,
`errore` (uno per valore sbagliato), `esclusioni`, `esclusione-<attributo>`, `togli-<attributo>`,
`nessuna-esclusione`, `nuovo-attributo`, `nuovo-tipo`, `aggiungi-esclusione`, `link-home`.
"""

import logging
import uuid
from collections.abc import Sequence

from nicegui import ui
from spesometro_core import Attributo, TipoEsclusione
from spesometro_core.guardrail import MESSAGGIO_SESSIONE_NON_VALIDA
from spesometro_core.lista import Esclusione, catena_abituale
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.lista import giorni_di_spesa, leggi_preferenze
from spesometro_db.preferenze import aggiungi_esclusione, salva_preferenze, togli_esclusione
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.orologio import Orologio
from spesometro_web.preferenze import testi
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import link_azione
from spesometro_web.stile.componenti import titolo as titolo_pagina

log = logging.getLogger(__name__)

PERCORSO_PREFERENZE = "/preferenze"

# Database giù (`SQLAlchemyError`, `OSError`) o un valore fuori dagli enum (`ValueError`). Non
# `Exception`: `CancelledError` e gli errori di programma salgono.
_ERRORI_DEL_DATABASE = (SQLAlchemyError, OSError, ValueError)


async def _esclusioni(
    session_factory: FabbricaSessioni, user_id: uuid.UUID
) -> tuple[Esclusione, ...]:
    async with session_factory() as session:
        return (await leggi_preferenze(session, user_id=user_id)).esclusioni


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_PREFERENZE)
    async def pagina_preferenze() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        # Le notifiche partono da qui: il bottone premuto può essere già sparito con un refresh.
        avvisi = titolo_pagina("Preferenze")

        def avvisa(testo: str, tipo: str | None = None) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        try:
            async with session_factory() as session:
                preferenze = await leggi_preferenze(session, user_id=user_id)
                giorni = await giorni_di_spesa(session, user_id=user_id)
        except _ERRORI_DEL_DATABASE as errore:
            log.warning("Preferenze non lette: %s", type(errore).__name__)
            ui.label(testi.TESTO_NON_DISPONIBILE).mark("preferenze-non-disponibile")
            return None
        dedotta = catena_abituale(None, giorni, oggi=oggi_in_italia(orologio()))

        with ui.column().classes("sc-modulo").mark("preferenze"):
            ui.label("Lista").classes("text-lg")
            catena = ui.select(
                testi.opzioni_catena_abituale(dedotta),
                label="Catena abituale",
                value=(
                    "" if preferenze.catena_abituale is None else preferenze.catena_abituale.value
                ),
            ).mark("catena-abituale")
            ui.label(testi.testo_dedotta(dedotta)).classes("text-caption").mark("catena-dedotta")
            carte = (
                ui.select(
                    testi.opzioni_carte(),
                    label="Carte fedeltà",
                    multiple=True,
                    value=[
                        c.value
                        for c in preferenze.carte_fedelta
                        if c.value in testi.opzioni_carte()
                    ],
                )
                .props("use-chips")
                .mark("carte-fedelta")
            )
            soglia = ui.input(
                "Soglia di viaggio (€)",
                value=testi.numero_campo(preferenze.risparmio_minimo_per_negozio),
            ).mark("soglia")
            ui.label(
                "Una catena in più entra nella lista solo se fa risparmiare almeno questa cifra."
            ).classes("text-caption")
            negozi = ui.select(
                list(testi.MAX_NEGOZI),
                label="Numero massimo di negozi",
                value=(
                    preferenze.max_negozi if preferenze.max_negozi in testi.MAX_NEGOZI else None
                ),
            ).mark("max-negozi")
            ui.label("Scorta extra").classes("text-lg")
            sconto = ui.input(
                "Sconto minimo sul prezzo che paghi di solito (%)",
                value=testi.percentuale_campo(preferenze.scorta_sconto_minimo),
            ).mark("sconto-minimo")
            budget = ui.input(
                "Budget per lista (€)", value=testi.numero_campo(preferenze.scorta_budget)
            ).mark("budget")
            errori = ui.column()

            async def salva() -> None:
                nuove, problemi = testi.valida(
                    catena_abituale=catena.value,
                    carte_fedelta=carte.value,
                    soglia=str(soglia.value),
                    max_negozi=negozi.value,
                    sconto_percento=str(sconto.value),
                    budget=str(budget.value),
                )
                errori.clear()
                if nuove is None:
                    with errori:
                        for problema in problemi:
                            ui.label(problema).classes("text-negative").mark("errore")
                    return
                try:
                    salvate = await salva_preferenze(
                        session_factory, user_id=user_id, preferenze=nuove
                    )
                except _ERRORI_DEL_DATABASE as errore:
                    log.warning("Preferenze non salvate: %s", type(errore).__name__)
                    avvisa(testi.TESTO_NON_SALVATE, "negative")
                    return
                if not salvate:  # il conto non c'è più
                    avvisa(MESSAGGIO_SESSIONE_NON_VALIDA, "negative")
                    return
                avvisa(testi.TESTO_SALVATE, "positive")

            ui.button("Salva", on_click=salva).mark("salva")

        ui.label("Esclusioni alimentari").classes("text-lg")
        ui.label(testi.TESTO_TIPI_ESCLUSIONE).classes("text-caption")

        @ui.refreshable
        def esclusioni(elenco: Sequence[Esclusione]) -> None:
            with ui.column().mark("esclusioni"):
                if not elenco:
                    ui.label(testi.TESTO_NESSUNA_ESCLUSIONE).mark("nessuna-esclusione")
                for e in elenco:
                    with ui.row().classes("items-center").mark(f"esclusione-{e.attributo.value}"):
                        ui.label(testi.testo_esclusione(e.attributo, e.tipo))
                        # Un'azione della persona: link blu (DESIGN.md, «Bottoni»).
                        link_azione("Togli", lambda a=e.attributo: togli(a)).mark(
                            f"togli-{e.attributo.value}"
                        )
            escluse = {e.attributo for e in elenco}
            libere = {a.value: n for a, n in testi.NOMI_ATTRIBUTO.items() if a not in escluse}
            if not libere:
                return
            with ui.row().classes("items-center"):
                # Larghi quanto la voce più lunga, con l'etichetta sopra (rifiniture 09).
                attributo = (
                    ui.select(libere, label="Attributo")
                    .props("outlined dense")
                    .classes("sc-campo-largo")
                    .mark("nuovo-attributo")
                )
                tipo = (
                    ui.select(
                        {t.value: n for t, n in testi.NOMI_TIPO.items()},
                        label="Tipo",
                        value=TipoEsclusione.ALLERGIA.value,
                    )
                    .props("outlined dense")
                    .classes("sc-campo-largo")
                    .mark("nuovo-tipo")
                )
                ui.button("Aggiungi", on_click=lambda: aggiungi(attributo.value, tipo.value)).mark(
                    "aggiungi-esclusione"
                )

        async def aggiorna() -> None:
            try:
                elenco = await _esclusioni(session_factory, user_id)
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Esclusioni non lette: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_DISPONIBILE, "negative")
                return
            esclusioni.refresh(elenco)

        async def aggiungi(attributo: str | None, tipo: str | None) -> None:
            if not attributo or not tipo:
                avvisa("Scegli l'attributo e il tipo.", "warning")
                return
            try:
                await aggiungi_esclusione(
                    session_factory,
                    user_id=user_id,
                    attributo=Attributo(attributo),
                    tipo=TipoEsclusione(tipo),
                )
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Esclusione non aggiunta: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_SALVATE, "negative")
                return
            await aggiorna()

        async def togli(attributo: Attributo) -> None:
            try:
                await togli_esclusione(session_factory, user_id=user_id, attributo=attributo)
            except _ERRORI_DEL_DATABASE as errore:
                log.warning("Esclusione non tolta: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_SALVATE, "negative")
                return
            await aggiorna()

        esclusioni(preferenze.esclusioni)
        return None
