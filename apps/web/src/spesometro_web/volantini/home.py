"""I volantini nella home: preparazioni aperte e volantini in lavorazione, accanto alle bozze.

La lettura è iniettata (`LetturaVolantiniHome`) come quella delle bozze: i test senza database
ne passano una vuota. I link a `/volantini` e `/offerte` non dipendono da questa lettura: la home
li mostra sempre, anche col database giù.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from nicegui import ui
from spesometro_core import StatoJob
from spesometro_core.offerte_volantino import StatoVolantino
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import (
    PreparazioneLetta,
    VolantinoLetto,
    preparazioni_aperte,
    volantini_dell_utente,
)

from spesometro_web.volantini.pagina_caricamento import PREFISSO_PREPARAZIONE
from spesometro_web.volantini.pagina_preparazione import percorso_volantino
from spesometro_web.volantini.pagina_volantino import stato_di
from spesometro_web.volantini.testi import nome_catena, testo_avanzamento, testo_validita


@dataclass(frozen=True)
class VolantiniHome:
    preparazioni: list[PreparazioneLetta] = field(default_factory=list)
    in_lavorazione: list[VolantinoLetto] = field(default_factory=list)


type LetturaVolantiniHome = Callable[[uuid.UUID], Awaitable[VolantiniHome]]


async def nessun_volantino(user_id: uuid.UUID) -> VolantiniHome:
    return VolantiniHome()


def lettura_volantini_home(session_factory: FabbricaSessioni) -> LetturaVolantiniHome:
    async def leggi(user_id: uuid.UUID) -> VolantiniHome:
        preparazioni = await preparazioni_aperte(session_factory, user_id=user_id)
        volantini = await volantini_dell_utente(session_factory, user_id=user_id)
        in_lavorazione = [v for v in volantini if stato_di(v) is StatoVolantino.IN_LAVORAZIONE]
        return VolantiniHome(preparazioni, in_lavorazione)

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


def mostra_volantini_home(stato: VolantiniHome) -> None:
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
