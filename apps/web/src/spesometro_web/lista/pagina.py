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
from decimal import Decimal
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
from spesometro_web.stile.componenti import (
    bottone_primario,
    etichetta,
    link_azione,
    macchina,
    titolo,
    titolo_sezione,
)

log = logging.getLogger(__name__)

PERCORSO_LISTA = "/lista"


def _segni_riga(r: dict[str, Any], *, sola_scorta: bool, marca: bool) -> None:
    """Prezzo e fonte, promemoria e badge di una riga: uguali in proposta e in lista approvata.
    `marca`: i selettori dei test, solo nella proposta (l'approvata ha i suoi)."""

    def m(elemento: ui.element, marker: str) -> None:
        if marca:
            elemento.mark(marker)

    with ui.column().classes("gap-0 sc-motivi"):
        if r.get("prezzo") is None:
            m(macchina(testi.TESTO_PREZZO_SCONOSCIUTO), "prezzo-sconosciuto")
        else:
            ui.label(testi.testo_prezzo(r)).classes("sc-mono sc-secondario")
        if r.get("promemoria") and not sola_scorta:
            m(ui.label(r["promemoria"]).classes("sc-mono sc-secondario"), "promemoria")
        with ui.row().classes("items-center gap-2"):
            if Decimal(r.get("scorta_extra") or "0") > 0:
                m(etichetta(testi.TESTO_SCORTA_EXTRA), "scorta-extra")
            if "da_verificare" in r.get("scarti", []):
                m(macchina(testi.TESTO_DA_VERIFICARE).classes("sc-avviso"), "da-verificare")
            if r.get("stima_provvisoria"):
                m(macchina("stima provvisoria"), "stima-provvisoria")
            if r.get("non_rivisto"):
                badge_non_rivisto()


def _riga_approvata(r: dict[str, Any]) -> None:
    """Una riga della lista approvata: quantità, nome, costo e segni, senza azioni."""
    chiave = r.get("chiave", r.get("group_id"))
    sola_scorta = bool(r.get("sola_scorta"))
    with ui.column().classes("sc-scontrino-riga gap-1").mark(f"approvata-riga-{chiave}"):
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            ui.label(
                f"{testi.numero(Decimal(str(r.get('quantita', '0'))))} {r.get('unita_base', '')}"
            ).classes("sc-mono sc-quantita")
            ui.label(str(r.get("nome", ""))).classes("font-medium grow min-w-0")
            ui.label(testi.testo_costo(r) or "—").classes("sc-mono sc-costo")
        _segni_riga(r, sola_scorta=sola_scorta, marca=False)


def mostra_righe_approvate(righe: list[dict[str, Any]], spiegazione: list[str]) -> None:
    """La lista approvata con la resa della proposta, in sola lettura (rifiniture 08): righe per
    catena con prezzi, fonti e badge, totale per catena, «Perché così». L'etichetta «abituale /
    +1 viaggio» non si ricostruisce dalle righe salvate e si omette."""
    with ui.element("div").classes("sc-scontrini"):
        for catena, gruppo in testi.righe_per_catena({"righe": righe}):
            with (
                ui.column()
                .classes("sc-scontrino sc-scontrino-approvato gap-0")
                .mark(f"approvata-catena-{catena}")
            ):
                with ui.element("div").classes("sc-intestazione-scontrino"):
                    ui.label(testi.nome_catena(catena).upper()).classes("sc-catena")
                for r in gruppo:
                    _riga_approvata(dict(r))
                with ui.element("div").classes("sc-scontrino-totale"):
                    ui.label("Totale")
                    ui.label(testi.totale_catena(gruppo))
    if spiegazione:
        with ui.column().classes("sc-cassa gap-1").mark("approvata-spiegazione"):
            etichetta("Perché così")
            for frase in spiegazione:
                ui.label(frase).classes("sc-mono")


def registra(*, servizio: ServizioLista, orologio: Orologio) -> None:
    @ui.page(PERCORSO_LISTA)
    async def pagina_lista() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        # Le notifiche partono da qui: il bottone premuto può essere già sparito con un refresh.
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
            # Con le righe salvate, uno scontrino per catena dentro una colonna semplice
            # (niente scontrino dentro scontrino); senza (liste vecchie), il solo testo.
            classi = "w-full gap-3" if lista.righe else "sc-scontrino sc-scontrino-approvato gap-2"
            # L'animazione solo nel momento dell'approvazione, non a ogni visita.
            if appena_approvata:
                classi += " sc-esce"
            with ui.column().classes(classi).mark("approvata"):
                etichetta("Ultima lista approvata")
                ui.label(testi.testo_approvata_da_te(lista.approvata_il)).classes(
                    "sc-approvata"
                ).mark("approvata-da-te")
                if lista.righe:
                    mostra_righe_approvate([dict(r) for r in lista.righe], list(lista.spiegazione))
                else:
                    ui.label(lista.testo).classes("sc-mono sc-testo-lista")
                if lista.totale is not None:
                    ui.label(
                        testi.testo_totale({"totale": lista.totale, "risparmio": lista.risparmio})
                    ).classes("sc-scontrino-totale sc-totale-testo")

                def copia(testo: str = lista.testo) -> None:
                    ui.clipboard.write(testo)
                    ui.notify(testi.TESTO_COPIATA)

                link_azione("Copia", copia).mark("copia")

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
                    bottone_primario(testi.TESTO_PREPARA, prepara).mark("prepara")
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
                _segni_riga(r, sola_scorta=sola_scorta, marca=True)
                with ui.row().classes("gap-3"):
                    link_azione("togli", lambda t=togli: rispondi(lista_id, t)).mark(
                        f"togli-{chiave}"
                    )
                    if not sola_scorta:
                        link_azione(
                            testi.TESTO_NE_HO_ANCORA.lower(), lambda r=r: ne_ho_ancora(lista_id, r)
                        ).mark(f"ne-ho-ancora-{chiave}")

        def _mostra_proposta(lista_id: uuid.UUID, dati: dict[str, Any]) -> None:
            if dati.get("vuota"):
                with ui.column().classes("sc-carta sc-vuota gap-3"):
                    ui.label(testi.TESTO_LISTA_VUOTA).mark("lista-vuota")
                    link_azione("Scarta", lambda: rispondi(lista_id, {"azione": "scarta"})).mark(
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
            nomi = {r["group_id"]: str(r.get("nome", "")) for r in dati.get("righe", [])}

            async def ricalcola() -> None:
                # Solo le quantità cambiate: le altre restano calcolate (scorta extra compresa).
                quantita = {}
                for gid, campo in campi.items():
                    testo = str(campo.value or "").strip()
                    valore = testi.quantita_valida(testo)
                    if valore is None:
                        # Un messaggio, non un ricalcolo che ignora il campo (rifiniture 09).
                        avvisa(testi.testo_quantita_non_valida(testo, nomi[gid]), "warning")
                        return
                    if valore != iniziali[gid]:
                        quantita[gid] = testo
                await rispondi(lista_id, {"azione": "modifica", "quantita": quantita})

            with ui.row().classes("items-center gap-4"):
                bottone_primario(
                    testi.TESTO_APPROVO, lambda: rispondi(lista_id, {"azione": "approva"})
                ).mark("approva")
                link_azione("Ricalcola", ricalcola).mark("ricalcola")
                link_azione("Scarta", lambda: rispondi(lista_id, {"azione": "scarta"})).mark(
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
                    link_azione(testi.TESTO_PER_ORA_NO, per_ora_no).mark("per-ora-no")
                    bottone_primario(testi.TESTO_NON_LO_COMPRO_PIU, non_lo_compro).mark(
                        "non-lo-compro-piu"
                    )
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
