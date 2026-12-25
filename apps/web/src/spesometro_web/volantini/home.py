"""I volantini nella home: preparazioni aperte e volantini in lavorazione, accanto alle bozze,
e «Le offerte che ti riguardano» (ticket 05 di `verdetto-offerte`): fino a 10 offerte valide con
verdetto, prima le «conviene» dal risparmio maggiore, poi quelle senza storico.

La lettura è iniettata (`LetturaVolantiniHome`) come quella delle bozze: i test senza database
ne passano una vuota. I link a `/volantini` e `/offerte` non dipendono da questa lettura: la home
li mostra sempre, anche col database giù.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from nicegui import ui
from spesometro_core import StatoJob
from spesometro_core.offerte_volantino import StatoVolantino
from spesometro_core.scontrino import oggi_in_italia
from spesometro_core.verdetto import offerte_per_la_home
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.verdetti import OffertaConVerdetto, offerte_con_verdetto
from spesometro_db.volantini import (
    PreparazioneLetta,
    VolantinoLetto,
    preparazioni_aperte,
    volantini_dell_utente,
)

from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.stile.componenti import etichetta, macchina, titolo_sezione
from spesometro_web.stile.componenti import verdetto as componente_verdetto
from spesometro_web.volantini.home_testi import conviene
from spesometro_web.volantini.pagina_caricamento import PREFISSO_PREPARAZIONE
from spesometro_web.volantini.pagina_preparazione import percorso_volantino
from spesometro_web.volantini.pagina_volantino import stato_di
from spesometro_web.volantini.testi import (
    TESTO_ABBINAMENTO_AUTOMATICO,
    euro,
    nome_catena,
    testo_avanzamento,
    testo_con_marca,
    testo_confezione,
    testo_prezzo_unitario,
    testo_riferimento,
    testo_validita,
    testo_verdetto,
)

log = logging.getLogger(__name__)

PERCORSO_OFFERTE = "/offerte"


@dataclass(frozen=True)
class VolantiniHome:
    preparazioni: list[PreparazioneLetta] = field(default_factory=list)
    in_lavorazione: list[VolantinoLetto] = field(default_factory=list)
    offerte: list[OffertaConVerdetto] = field(default_factory=list)


type LetturaVolantiniHome = Callable[[uuid.UUID], Awaitable[VolantiniHome]]


async def nessun_volantino(user_id: uuid.UUID) -> VolantiniHome:
    return VolantiniHome()


def lettura_volantini_home(
    session_factory: FabbricaSessioni, orologio: Orologio = orologio_utc
) -> LetturaVolantiniHome:
    async def leggi(user_id: uuid.UUID) -> VolantiniHome:
        preparazioni = await preparazioni_aperte(session_factory, user_id=user_id)
        volantini = await volantini_dell_utente(session_factory, user_id=user_id)
        in_lavorazione = [v for v in volantini if stato_di(v) is StatoVolantino.IN_LAVORAZIONE]
        try:
            lette = await offerte_con_verdetto(
                session_factory, user_id=user_id, oggi=oggi_in_italia(orologio())
            )
        except asyncio.CancelledError:
            raise
        except Exception as errore:
            # Senza verdetti la home mostra comunque i volantini aperti. Solo il tipo nel log.
            log.warning("Offerte della home non lette: %s", type(errore).__name__)
            lette = []
        offerte = offerte_per_la_home(
            lette, verdetto_di=lambda o: o.verdetto, sconto_di=lambda o: o.offerta.sconto_dichiarato
        )
        return VolantiniHome(preparazioni, in_lavorazione, offerte)

    return leggi


def testo_preparazione(preparazione: PreparazioneLetta) -> str:
    if preparazione.stato == StatoJob.DONE.value:
        pagine = (preparazione.risultato or {}).get("numero_pagine") or 0
        parola = "pagina" if pagine == 1 else "pagine"
        return f"Volantino: testata da confermare ({pagine} {parola})"
    return "Volantino in preparazione"


def testo_in_lavorazione(volantino: VolantinoLetto) -> str:
    return (
        f"{nome_catena(volantino.catena)}, "
        f"{testo_validita(volantino.validita_da, volantino.validita_a)}: "
        f"{testo_avanzamento(volantino.pagine)}"
    )


def testo_offerta_home(con_verdetto: OffertaConVerdetto) -> str:
    """«Lidl, Milbona — Latte PS, 0,99 € per 500 g: Conviene: −18% rispetto a …»; la confezione
    sempre, accanto al verdetto (ADR 0024)."""
    offerta = con_verdetto.offerta
    testo = f"{nome_catena(offerta.catena)}, {testo_con_marca(offerta.testo_grezzo, offerta.marca)}"
    if offerta.prezzo_confezione is not None:
        testo += f", {euro(offerta.prezzo_confezione)}"
    confezione = testo_confezione(offerta.confezione_quantita, offerta.confezione_unita)
    if confezione:
        testo += f" per {confezione}"
    if con_verdetto.verdetto is not None:
        testo += f": {testo_verdetto(con_verdetto.verdetto)}"
    return testo


def _cartellino(con_verdetto: OffertaConVerdetto) -> None:
    """Il cartellino da scaffale di un'offerta «conviene» (DESIGN.md, «Cartellino»). La frase
    completa (`testo_offerta_home`) è per i lettori di schermo e porta il selettore."""
    offerta, verdetto = con_verdetto.offerta, con_verdetto.verdetto
    giallo = conviene(con_verdetto)
    with ui.element("article").classes(
        "sc-cartellino" + (" sc-cartellino-conviene" if giallo else "")
    ):
        ui.label(testo_offerta_home(con_verdetto)).classes("sr-only").mark(
            f"offerta-home-{offerta.id}"
        )
        with ui.element("div").classes("contents").props('aria-hidden="true"'):
            with ui.row().classes("w-full justify-between no-wrap"):
                etichetta(nome_catena(offerta.catena))
                if offerta.validita_a is not None:
                    etichetta(f"fino al {offerta.validita_a.strftime('%d/%m')}")
            ui.label(testo_con_marca(offerta.testo_grezzo, offerta.marca)).classes(
                "text-base font-semibold leading-tight"
            )
            with ui.row().classes("w-full justify-between items-end no-wrap"):
                if offerta.prezzo_confezione is not None:
                    ui.label(euro(offerta.prezzo_confezione)).classes("sc-prezzo")
                with ui.column().classes("gap-0 items-end"):
                    ui.label(testo_prezzo_unitario(offerta.prezzo_unitario, offerta.unita)).classes(
                        "sc-mono"
                    )
                    confezione = testo_confezione(
                        offerta.confezione_quantita, offerta.confezione_unita
                    )
                    if confezione:
                        ui.label(f"per {confezione}").classes("sc-mono")
            if verdetto is not None:
                with ui.element("div").classes("sc-cartellino-filetto"):
                    componente_verdetto(verdetto)
                riferimento = testo_riferimento(verdetto)
                if riferimento:
                    ui.label(riferimento[0].upper() + riferimento[1:]).classes("text-sm")
            if con_verdetto.piu_bassa_tra_le_catene:
                etichetta("il più basso tra le catene")
        if verdetto is not None and verdetto.abbinamento_automatico:
            macchina(TESTO_ABBINAMENTO_AUTOMATICO).mark(f"abbinamento-automatico-home-{offerta.id}")


def _riga_senza_storico(con_verdetto: OffertaConVerdetto) -> None:
    """Una riga di registro per le offerte senza verdetto «conviene»: il solo confronto tra
    catene o lo sconto dichiarato."""
    offerta, verdetto = con_verdetto.offerta, con_verdetto.verdetto
    with ui.element("div").classes("sc-registro-riga sc-riga-home"):
        ui.label(testo_offerta_home(con_verdetto)).classes("sr-only").mark(
            f"offerta-home-{offerta.id}"
        )
        etichetta(nome_catena(offerta.catena)).props('aria-hidden="true"')
        ui.label(testo_con_marca(offerta.testo_grezzo, offerta.marca)).props('aria-hidden="true"')
        prezzo = euro(offerta.prezzo_confezione) if offerta.prezzo_confezione is not None else ""
        ui.label(prezzo).classes("sc-prezzo-riga sc-destra").props('aria-hidden="true"')
        with ui.row().classes("gap-2 items-center"):
            if verdetto is not None:
                componente_verdetto(verdetto).props('aria-hidden="true"')
                if verdetto.abbinamento_automatico:
                    macchina(TESTO_ABBINAMENTO_AUTOMATICO).mark(
                        f"abbinamento-automatico-home-{offerta.id}"
                    )
            if con_verdetto.piu_bassa_tra_le_catene:
                etichetta("il più basso tra le catene")


def mostra_offerte_home(offerte: list[OffertaConVerdetto]) -> None:
    """I cartellini delle «conviene», poi le altre come righe; ordine di `offerte_per_la_home`."""
    if not offerte:
        return
    gialle = [o for o in offerte if conviene(o)]
    altre = [o for o in offerte if not conviene(o)]
    with ui.column().classes("w-full gap-6").mark("offerte-che-ti-riguardano"):
        if gialle:
            with ui.element("div").classes("sc-griglia-cartellini"):
                for con_verdetto in gialle:
                    _cartellino(con_verdetto)
        if altre:
            titolo_sezione("Senza storico: solo il confronto tra catene")
            with ui.element("div").classes("sc-carta-tratteggiata"):
                for con_verdetto in altre:
                    _riga_senza_storico(con_verdetto)
        ui.link("Tutte le offerte", PERCORSO_OFFERTE).mark("link-tutte-le-offerte")


def mostra_volantini_aperti(stato: VolantiniHome) -> None:
    """Preparazioni da confermare e volantini in lavorazione, nella colonna «Da fare»."""
    if not (stato.preparazioni or stato.in_lavorazione):
        return
    with ui.column().classes("w-full gap-1").mark("volantini-aperti"):
        etichetta("Volantini")
        for preparazione in stato.preparazioni:
            ui.link(
                testo_preparazione(preparazione), f"{PREFISSO_PREPARAZIONE}{preparazione.id}"
            ).mark("preparazione-aperta")
        for volantino in stato.in_lavorazione:
            ui.link(testo_in_lavorazione(volantino), percorso_volantino(volantino.id)).mark(
                "volantino-in-lavorazione"
            )
