"""Pagina `/lista`: lista ottimizzata con approvazione (ADR 0026, spec `lista-ottimizzata`).

In alto l'ultima lista approvata con «Copia»; poi la proposta aperta del grafo, divisa per
catena con prezzi, fonti, costi, badge, totali e spiegazione, con «Togli» e la quantità per
riga, «Ricalcola», «Approva» e «Scarta»; senza proposta «Prepara la lista». Utente dalla
sessione, mai dall'URL. Col database giù o senza checkpointer un messaggio, non un errore.

Selettori per i test: `lista` (proposta), `lista-vuota`, `lista-non-disponibile`, `prepara`,
`spiegazione`, `catena-<catena>`, `riga-<chiave>`, `quantita-<chiave>`,
`togli-<chiave>` (chiave = group_id, `<group_id>:scorta` per la sola scorta extra),
`promemoria`, `prezzo-sconosciuto`, `scorta-extra`, `da-verificare`,
`stima-provvisoria`, `non-rivisto`, `totale`, `ricalcola`, `approva`, `scarta`,
`approvata`, `copia`, `link-home`, `link-preferenze`.
"""

import asyncio
import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.demo import fascia_demo
from spesometro_web.lista import testi
from spesometro_web.lista.servizio import ListaNonDisponibile, ServizioLista
from spesometro_web.orologio import Orologio
from spesometro_web.preferenze import PERCORSO_PREFERENZE
from spesometro_web.sessione import utente_corrente_id

log = logging.getLogger(__name__)

PERCORSO_LISTA = "/lista"


def _badge(testo: str, marker: str, colore: str = "grey") -> None:
    ui.badge(testo, color=colore).props("outline").mark(marker)


def registra(*, servizio: ServizioLista, orologio: Orologio) -> None:
    @ui.page(PERCORSO_LISTA)
    async def pagina_lista() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        fascia_demo(user_id)

        # Le notifiche partono da qui: il bottone premuto può essere già sparito con un refresh.
        avvisi = ui.label("Lista").classes("text-2xl")

        def avvisa(testo: str, tipo: str | None = None) -> None:
            with avvisi:
                ui.notify(testo, type=tipo)

        with ui.row():
            ui.link("Home", "/").mark("link-home")
            ui.link("Preferenze", PERCORSO_PREFERENZE).mark("link-preferenze")

        @ui.refreshable
        async def approvata() -> None:
            try:
                lista = await servizio.approvata(user_id)
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning("Lista approvata non letta: %s", type(errore).__name__)
                return
            if lista is None:
                return
            with ui.card().mark("approvata"):
                ui.label("Ultima lista approvata").classes("text-lg")
                ui.label(testi.testo_data_approvazione(lista.approvata_il)).classes("text-caption")
                ui.label(lista.testo).style("white-space: pre-line")
                if lista.totale is not None:
                    ui.label(
                        testi.testo_totale({"totale": lista.totale, "risparmio": lista.risparmio})
                    )

                def copia(testo: str = lista.testo) -> None:
                    ui.clipboard.write(testo)
                    ui.notify(testi.TESTO_COPIATA)

                ui.button("Copia", on_click=copia).mark("copia")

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
                ui.label(testi.TESTO_NESSUNA_PROPOSTA)
                ui.button(testi.TESTO_PREPARA, on_click=prepara).mark("prepara")
                return
            lista_id, dati = aperta
            _mostra_proposta(lista_id, dati)

        def _mostra_riga(
            lista_id: uuid.UUID, r: dict[str, Any], campi: dict[str, ui.input]
        ) -> None:
            gid, chiave = r["group_id"], r.get("chiave", r["group_id"])
            sola_scorta = bool(r.get("sola_scorta"))
            with ui.card().mark(f"riga-{chiave}"):
                with ui.row().classes("items-center"):
                    ui.label(r["nome"]).classes("text-bold")
                    if sola_scorta:
                        # La scorta extra non si modifica: si tiene o si toglie.
                        ui.label(f"{testi.numero(Decimal(r['quantita']))} {r['unita_base']}")
                        togli: dict[str, Any] = {"azione": "modifica", "senza_scorta": [gid]}
                    else:
                        campi[gid] = (
                            ui.input(value=testi.numero(Decimal(r["quantita"])))
                            .props("dense outlined style=width:6em")
                            .mark(f"quantita-{chiave}")
                        )
                        ui.label(r["unita_base"])
                        togli = {"azione": "modifica", "tolte": [gid]}
                    costo = testi.testo_costo(r)
                    if costo is not None:
                        ui.label(costo)
                    ui.button("Togli", on_click=lambda t=togli: rispondi(lista_id, t)).props(
                        "flat dense"
                    ).mark(f"togli-{chiave}")
                with ui.row().classes("items-center"):
                    if r.get("prezzo") is None:
                        _badge(testi.TESTO_PREZZO_SCONOSCIUTO, "prezzo-sconosciuto")
                    else:
                        ui.label(testi.testo_prezzo(r)).classes("text-caption")
                    if Decimal(r.get("scorta_extra") or "0") > 0:
                        _badge(testi.TESTO_SCORTA_EXTRA, "scorta-extra", "positive")
                    if "da_verificare" in r.get("scarti", []):
                        _badge(testi.TESTO_DA_VERIFICARE, "da-verificare", "warning")
                    if r.get("stima_provvisoria"):
                        _badge("stima provvisoria", "stima-provvisoria")
                    if r.get("non_rivisto"):
                        badge_non_rivisto()
                if r.get("promemoria") and not sola_scorta:
                    ui.label(r["promemoria"]).classes("text-caption").mark("promemoria")

        def _mostra_proposta(lista_id: uuid.UUID, dati: dict[str, Any]) -> None:
            if dati.get("vuota"):
                ui.label(testi.TESTO_LISTA_VUOTA).mark("lista-vuota")
                with ui.row():
                    ui.button(
                        "Scarta", on_click=lambda: rispondi(lista_id, {"azione": "scarta"})
                    ).mark("scarta")
                return
            campi: dict[str, ui.input] = {}  # group_id → quantità, solo righe non di scorta
            with ui.column().mark("lista"):
                with ui.column().mark("spiegazione"):
                    for frase in dati.get("spiegazione", []):
                        ui.label(frase)
                for catena, righe in testi.righe_per_catena(dati):
                    with ui.column().mark(f"catena-{catena}"):
                        ui.label(
                            f"{testi.nome_catena(catena)} · {testi.totale_catena(righe)}"
                        ).classes("text-lg")
                        for r in righe:
                            _mostra_riga(lista_id, r, campi)
                ui.label(testi.testo_totale(dati)).classes("text-bold").mark("totale")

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

            with ui.row():
                ui.button("Ricalcola", on_click=ricalcola).mark("ricalcola")
                ui.button(
                    "Approva", on_click=lambda: rispondi(lista_id, {"azione": "approva"})
                ).props("color=positive").mark("approva")
                ui.button(
                    "Scarta", on_click=lambda: rispondi(lista_id, {"azione": "scarta"})
                ).props("flat").mark("scarta")

        async def prepara() -> None:
            try:
                await servizio.prepara(user_id, oggi_in_italia(orologio()))
            except asyncio.CancelledError:
                raise
            except Exception as errore:
                log.warning("Lista non preparata: %s", type(errore).__name__)
                avvisa(testi.TESTO_NON_DISPONIBILE, "negative")
            proposta.refresh()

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
                approvata.refresh()
            elif esito == "scartata":
                avvisa(testi.TESTO_SCARTATA)
            elif esito == "non_salvata":
                avvisa(testi.TESTO_NON_SALVATA, "warning")
            proposta.refresh()

        await approvata()
        await proposta()
        return None
