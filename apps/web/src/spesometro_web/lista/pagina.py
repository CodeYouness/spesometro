"""Pagina `/lista`: lista ottimizzata con approvazione (ADR 0026, spec `lista-ottimizzata`).

In alto l'ultima lista approvata con «Copia»; poi la proposta aperta del grafo, divisa per
catena con prezzi, fonti, costi, badge, totali e spiegazione, con «Togli» e la quantità per
riga, «Ricalcola», «Approva» e «Scarta»; senza proposta «Prepara la lista». Utente dalla
sessione, mai dall'URL. Col database giù o senza checkpointer un messaggio, non un errore.

Selettori per i test: `lista` (proposta), `lista-vuota`, `lista-non-disponibile`, `prepara`,
`spiegazione`, `catena-<catena>`, `riga-<chiave>`, `quantita-<chiave>`,
`togli-<chiave>` (chiave = group_id, `<group_id>:scorta` per la sola scorta extra),
`ne-ho-ancora-<chiave>` (non sulle righe di sola scorta), `dialogo-non-lo-compro`, `per-ora-no`,
`non-lo-compro-piu`,
`promemoria`, `prezzo-sconosciuto`, `scorta-extra`, `da-verificare`,
`stima-provvisoria`, `non-rivisto`, `totale`, `ricalcola`, `approva`, `scarta`,
`approvata`, `approvata-da-te`, `copia`, `link-preferenze` (`link-home` è nella cornice).
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.cornice import cornice
from spesometro_web.lista import testi
from spesometro_web.lista.servizio import ListaNonDisponibile, ServizioLista
from spesometro_web.orologio import Orologio
from spesometro_web.preferenze import PERCORSO_PREFERENZE
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import etichetta, macchina, titolo, titolo_sezione

log = logging.getLogger(__name__)

PERCORSO_LISTA = "/lista"


def registra(*, servizio: ServizioLista, orologio: Orologio) -> None:
    @ui.page(PERCORSO_LISTA)
    async def pagina_lista() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        # Le notifiche partono da qui: il bottone premuto può essere già sparito con un refresh.
        etichetta(testi.TESTO_SOPRATITOLO)
        avvisi = titolo("Lista")

        def avvisa(testo: str, tipo: str | None = None) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        @ui.refreshable
        async def approvata(appena_approvata: bool = False) -> None:
            try:
                lista = await servizio.approvata(user_id)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning("Lista approvata non letta: %s", type(errore).__name__)
                return
            if lista is None:
                return
            classi = "sc-scontrino sc-scontrino-approvato gap-2"
            # L'animazione solo nel momento dell'approvazione, non a ogni visita.
            if appena_approvata:
                classi += " sc-esce"
            with ui.column().classes(classi).mark("approvata"):
                etichetta("Ultima lista approvata")
                ui.label(testi.testo_approvata_da_te(lista.approvata_il)).classes(
                    "sc-approvata"
                ).mark("approvata-da-te")
                ui.label(lista.testo).classes("sc-mono sc-testo-lista")
                if lista.totale is not None:
                    ui.label(
                        testi.testo_totale({"totale": lista.totale, "risparmio": lista.risparmio})
                    ).classes("sc-scontrino-totale sc-totale-testo")

                def copia(testo: str = lista.testo) -> None:
                    ui.clipboard.write(testo)
                    ui.notify(testi.TESTO_COPIATA)

                ui.button("Copia la lista", on_click=copia).props(
                    "flat dense no-caps color=secondary"
                ).classes("sc-link-azione").mark("copia")

        @ui.refreshable
        async def proposta() -> None:
            try:
                aperta = await servizio.proposta(user_id)
            except asyncio.CancelledError:
                raise
            except ListaNonDisponibile:
                ui.label(testi.TESTO_NON_DISPONIBILE).mark("lista-non-disponibile")
                return
            except Exception as errore:
                log.warning("Proposta non letta: %s", type(errore).__name__)
                ui.label(testi.TESTO_NON_DISPONIBILE).mark("lista-non-disponibile")
                return
            if aperta is None:
                with ui.column().classes("sc-carta sc-vuota gap-3"):
                    ui.label(testi.TESTO_NESSUNA_PROPOSTA).classes("sc-secondario")
                    ui.button(testi.TESTO_PREPARA, on_click=prepara).props(
                        "unelevated no-caps color=primary"
                    ).mark("prepara")
                return
            lista_id, dati = aperta
            _mostra_proposta(lista_id, dati)

        def _mostra_riga(
            lista_id: uuid.UUID, r: dict[str, Any], campi: dict[str, ui.input]
        ) -> None:
            gid, chiave = r["group_id"], r.get("chiave", r["group_id"])
            sola_scorta = bool(r.get("sola_scorta"))
            with ui.column().classes("sc-scontrino-riga gap-1").mark(f"riga-{chiave}"):
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    if sola_scorta:
                        # La scorta extra non si modifica: si tiene o si toglie.
                        ui.label(
                            f"{testi.numero(Decimal(r['quantita']))} {r['unita_base']}"
                        ).classes("sc-mono sc-quantita")
                        togli: dict[str, Any] = {"azione": "modifica", "senza_scorta": [gid]}
                    else:
                        with ui.row().classes("items-center no-wrap gap-1 sc-quantita"):
                            campi[gid] = (
                                ui.input(value=testi.numero(Decimal(r["quantita"])))
                                .props("dense outlined input-class=sc-mono")
                                .classes("sc-campo-quantita")
                                .mark(f"quantita-{chiave}")
                            )
                            ui.label(r["unita_base"]).classes("sc-mono sc-secondario")
                        togli = {"azione": "modifica", "tolte": [gid]}
                    ui.label(r["nome"]).classes("font-medium grow min-w-0")
                    costo = testi.testo_costo(r)
                    ui.label(costo or "—").classes("sc-mono sc-costo")
                with ui.column().classes("gap-0 sc-motivi"):
                    if r.get("prezzo") is None:
                        macchina(testi.TESTO_PREZZO_SCONOSCIUTO).mark("prezzo-sconosciuto")
                    else:
                        ui.label(testi.testo_prezzo(r)).classes("sc-mono sc-secondario")
                    if r.get("promemoria") and not sola_scorta:
                        ui.label(r["promemoria"]).classes("sc-mono sc-secondario").mark(
                            "promemoria"
                        )
                    with ui.row().classes("items-center gap-2"):
                        if Decimal(r.get("scorta_extra") or "0") > 0:
                            etichetta(testi.TESTO_SCORTA_EXTRA).mark("scorta-extra")
                        if "da_verificare" in r.get("scarti", []):
                            macchina(testi.TESTO_DA_VERIFICARE).classes("sc-avviso").mark(
                                "da-verificare"
                            )
                        if r.get("stima_provvisoria"):
                            macchina("stima provvisoria").mark("stima-provvisoria")
                        if r.get("non_rivisto"):
                            badge_non_rivisto()
                with ui.row().classes("gap-3"):
                    ui.button("togli", on_click=lambda t=togli: rispondi(lista_id, t)).props(
                        "flat dense no-caps color=secondary"
                    ).classes("sc-link-azione").mark(f"togli-{chiave}")
                    if not sola_scorta:
                        ui.button(
                            testi.TESTO_NE_HO_ANCORA.lower(),
                            on_click=lambda r=r: ne_ho_ancora(lista_id, r),
                        ).props("flat dense no-caps color=secondary").classes(
                            "sc-link-azione"
                        ).mark(f"ne-ho-ancora-{chiave}")

        def _mostra_proposta(lista_id: uuid.UUID, dati: dict[str, Any]) -> None:
            if dati.get("vuota"):
                with ui.column().classes("sc-carta sc-vuota gap-3"):
                    ui.label(testi.TESTO_LISTA_VUOTA).mark("lista-vuota")
                    ui.button(
                        "Scarta", on_click=lambda: rispondi(lista_id, {"azione": "scarta"})
                    ).props("flat dense no-caps color=secondary").classes("sc-link-azione").mark(
                        "scarta"
                    )
                return
            campi: dict[str, ui.input] = {}  # group_id → quantità, solo righe non di scorta
            with ui.column().classes("w-full gap-4").mark("lista"):
                etichetta(testi.TESTO_PROPOSTA)
                with ui.element("div").classes("sc-scontrini"):
                    for catena, righe in testi.righe_per_catena(dati):
                        with ui.column().classes("sc-scontrino gap-0").mark(f"catena-{catena}"):
                            with ui.element("div").classes("sc-intestazione-scontrino"):
                                ui.label(testi.nome_catena(catena).upper()).classes("sc-catena")
                                etichetta(testi.testo_ruolo_catena(dati, catena))
                            for r in righe:
                                _mostra_riga(lista_id, r, campi)
                            with ui.element("div").classes("sc-scontrino-totale"):
                                ui.label("Totale")
                                ui.label(testi.totale_catena(righe))
                with ui.column().classes("sc-cassa gap-1").mark("spiegazione"):
                    etichetta("Perché così")
                    for frase in dati.get("spiegazione", []):
                        ui.label(frase).classes("sc-mono")
                ui.label(testi.testo_totale(dati)).classes("sc-totale-lista").mark("totale")

            iniziali = {
                r["group_id"]: Decimal(r["quantita"])
                for r in dati.get("righe", [])
                if not r.get("sola_scorta")
            }

            async def ricalcola() -> None:
                # Solo le quantità cambiate: le altre restano calcolate (scorta extra compresa).
                quantita = {}
                for gid, campo in campi.items():
                    testo = str(campo.value or "").strip()
                    try:
                        valore = Decimal(testo.replace(",", "."))
                    except InvalidOperation:
                        continue
                    if valore != iniziali[gid]:
                        quantita[gid] = testo
                await rispondi(lista_id, {"azione": "modifica", "quantita": quantita})

            with ui.row().classes("items-center gap-4"):
                ui.button(
                    testi.TESTO_APPROVO,
                    on_click=lambda: rispondi(lista_id, {"azione": "approva"}),
                ).props("unelevated no-caps color=primary").mark("approva")
                ui.button("Ricalcola", on_click=ricalcola).props(
                    "flat dense no-caps color=secondary"
                ).classes("sc-link-azione").mark("ricalcola")
                ui.button(
                    "Scarta", on_click=lambda: rispondi(lista_id, {"azione": "scarta"})
                ).props("flat dense no-caps color=secondary").classes("sc-link-azione").mark(
                    "scarta"
                )
                ui.link("Soglia di viaggio e catene", PERCORSO_PREFERENZE).classes("text-sm").mark(
                    "link-preferenze"
                )

        async def prepara() -> None:
            try:
                await servizio.prepara(user_id, oggi_in_italia(orologio()))
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning("Lista non preparata: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_DISPONIBILE, "negative")
            proposta.refresh()

        async def ne_ho_ancora(lista_id: uuid.UUID, r: dict[str, Any]) -> None:
            """«Ne ho ancora» (ADR 0029): salva il feedback e toglie la riga come «Togli». Se
            sarebbe il secondo di seguito chiede prima se non lo compri più."""
            # Assente nei checkpoint di prima del magazzino completo.
            if not r.get("prossimo_e_il_secondo", False):
                await _scrivi_e_togli(lista_id, r["group_id"], servizio.ne_ho_ancora)
                return

            async def per_ora_no() -> None:
                dialogo.close()
                await _scrivi_e_togli(lista_id, r["group_id"], servizio.ne_ho_ancora)

            async def non_lo_compro() -> None:
                dialogo.close()
                await _scrivi_e_togli(lista_id, r["group_id"], servizio.non_lo_compro_piu)

            with (
                ui.dialog() as dialogo,
                ui.card().classes("sc-dialogo gap-3").mark("dialogo-non-lo-compro"),
            ):
                titolo_sezione(testi.TESTO_DOMANDA_NON_LO_COMPRO)
                ui.label(testi.testo_spiega_non_lo_compro(r["nome"]))
                with ui.row().classes("items-center gap-4"):
                    ui.button(testi.TESTO_PER_ORA_NO, on_click=per_ora_no).props(
                        "unelevated no-caps color=primary"
                    ).mark("per-ora-no")
                    ui.button(testi.TESTO_NON_LO_COMPRO_PIU, on_click=non_lo_compro).props(
                        "flat dense no-caps color=secondary"
                    ).classes("sc-link-azione").mark("non-lo-compro-piu")
            # Chiuso (anche col clic fuori, NiceGUI 4.0) non serve più: niente dialoghi accumulati.
            dialogo.on_value_change(lambda e: None if e.value else dialogo.delete())
            dialogo.open()

        async def _scrivi_e_togli(
            lista_id: uuid.UUID,
            group_id: str,
            scrivi: Callable[[uuid.UUID, uuid.UUID, date], Awaitable[bool]],
        ) -> None:
            """Scrive in una transazione propria, poi manda la stessa modifica di «Togli». Se la
            scrittura non riesce la proposta resta com'è."""
            try:
                scritto = await scrivi(user_id, uuid.UUID(group_id), oggi_in_italia(orologio()))
            except asyncio.CancelledError:
                raise
            except (SQLAlchemyError, OSError) as errore:  # non `Exception`: `CancelledError` passa
                log.warning("Feedback dalla lista non salvato: %s", type(errore).__name__)
                scritto = False
            if not scritto:
                avvisa(testi.TESTO_FEEDBACK_NON_SALVATO, "negative")
                return
            await rispondi(lista_id, {"azione": "modifica", "tolte": [group_id]})

        # Una risposta alla volta: due clic ravvicinati (Ricalcola e poi Scarta) riprenderebbero
        # insieme lo stesso grafo e uno dei due andrebbe perso.
        in_corso = asyncio.Lock()

        async def rispondi(lista_id: uuid.UUID, risposta: dict[str, Any]) -> None:
            async with in_corso:
                await _rispondi(lista_id, risposta)

        async def _rispondi(lista_id: uuid.UUID, risposta: dict[str, Any]) -> None:
            try:
                stato = await servizio.rispondi(user_id, lista_id, risposta)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning("Risposta alla lista non riuscita: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_DISPONIBILE, "negative")
                proposta.refresh()
                return
            esito = stato.get("esito")
            if esito == "approvata":
                avvisa(testi.TESTO_APPROVATA, "positive")
                approvata.refresh(appena_approvata=True)
            elif esito == "scartata":
                avvisa(testi.TESTO_SCARTATA)
            elif esito == "non_salvata":
                avvisa(testi.TESTO_NON_SALVATA, "warning")
            proposta.refresh()

        await approvata()
        await proposta()
        return None
