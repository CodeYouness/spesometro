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
from spesometro_web.volantini.pagina_caricamento import PREFISSO_PREPARAZIONE
from spesometro_web.volantini.pagina_preparazione import percorso_volantino
from spesometro_web.volantini.pagina_volantino import stato_di
from spesometro_web.volantini.testi import (
    TESTO_DA_CONFERMARE,
    euro,
    nome_catena,
    testo_avanzamento,
    testo_con_marca,
    testo_confezione,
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


def mostra_offerte_home(offerte: list[OffertaConVerdetto]) -> None:
    if not offerte:
        return
    with ui.column().mark("offerte-che-ti-riguardano"):
        ui.label("Le offerte che ti riguardano").classes("text-lg")
        for con_verdetto in offerte:
            with ui.row().classes("items-center"):
                ui.label(testo_offerta_home(con_verdetto)).mark(
                    f"offerta-home-{con_verdetto.offerta.id}"
                )
                verdetto = con_verdetto.verdetto
                if verdetto is not None and verdetto.abbinamento_da_confermare:
                    ui.badge(TESTO_DA_CONFERMARE).props("outline color=grey").mark(
                        f"da-confermare-home-{con_verdetto.offerta.id}"
                    )
        ui.link("Tutte le offerte", PERCORSO_OFFERTE).mark("link-tutte-le-offerte")


def mostra_volantini_home(stato: VolantiniHome) -> None:
    mostra_offerte_home(stato.offerte)
    if not (stato.preparazioni or stato.in_lavorazione):
        return
    with ui.column().mark("volantini-aperti"):
        ui.label("Volantini").classes("text-lg")
        for preparazione in stato.preparazioni:
            ui.link(
                testo_preparazione(preparazione), f"{PREFISSO_PREPARAZIONE}{preparazione.id}"
            ).mark("preparazione-aperta")
        for volantino in stato.in_lavorazione:
            ui.link(testo_in_lavorazione(volantino), percorso_volantino(volantino.id)).mark(
                "volantino-in-lavorazione"
            )
