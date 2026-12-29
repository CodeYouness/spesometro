"""Pagina `/volantini/<flyer_id>`: testata, avanzamento dell'estrazione e offerte salvate.

Finché ci sono pagine in estrazione un timer rilegge il volantino e ridisegna. Lo stato è
derivato dai `Job` di pagina (`stato_volantino`). Un volantino di un altro utente o inesistente
risponde come una pagina che non esiste.

«Riabbina le offerte», a volantino non in lavorazione, accoda un `matching_volantino` (uno solo
in attesa): serve per le offerte di un volantino già scaduto, che la riprova delle offerte
valide non prende, e dopo una calibrazione delle soglie. «Riabbina» e «Riprova le pagine
fallite» passano prima dai guardrail (ADR 0030): oltre un limite un avviso, nulla in coda.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable

from nicegui import ui
from spesometro_core.guardrail import Richiesta, messaggio_rifiuto
from spesometro_core.offerte_volantino import StatoVolantino, stato_volantino
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import (
    VolantinoLetto,
    accoda_matching_se_finito,
    elimina_volantino,
    riprova_pagine_fallite,
    volantino_letto,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.consumo_modello import riga_consumo
from spesometro_web.cornice import cornice
from spesometro_web.guardrail import (
    SENZA_QUOTA,
    TESTO_ESTRAZIONE_IN_ATTESA,
    LetturaAllarme,
    intervallo_di_rilettura,
    verifica_ammissione,
)
from spesometro_web.inesistente import pagina_inesistente, pagina_non_disponibile
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo as titolo_pagina
from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import elimina_file
from spesometro_web.volantini.pagina_preparazione import PREFISSO_VOLANTINO
from spesometro_web.volantini.testi import (
    NOMI_TIPO_TESTO,
    testo_avanzamento,
    testo_riusate,
    testo_scartate,
    testo_senza_file,
    testo_stato,
    testo_validita,
    titolo_volantino,
)

log = logging.getLogger(__name__)

PERCORSO_VOLANTINI = "/volantini"


def stato_di(volantino: VolantinoLetto) -> StatoVolantino:
    p = volantino.pagine
    return stato_volantino(
        incluso=volantino.incluso, totale=p.totale, fatte=p.fatte, fallite=p.fallite
    )


def mostra_volantino(
    volantino: VolantinoLetto,
    *,
    riprova: Callable[[], Awaitable[None]],
    elimina: Callable[[], Awaitable[None]],
    riabbina: Callable[[], Awaitable[None]],
    attende: bool = False,
    si_ricarica: bool = True,
) -> None:
    """Testata, stato, avanzamento, offerte; «riprova le pagine fallite», «riabbina le offerte»
    ed «elimina». `attende`: la coda aspetta che rientri l'allarme globale di spesa.
    `si_ricarica`: il caricamento dei volantini è acceso."""
    titolo = titolo_volantino(volantino.catena, volantino.insegna)
    titolo_pagina(titolo).mark("volantino-catena")
    ui.label(
        f"Validità: {testo_validita(volantino.validita_da, volantino.validita_a)}, "
        f"{NOMI_TIPO_TESTO.get(volantino.tipo, volantino.tipo)}"
    ).mark("volantino-validita")
    stato = stato_di(volantino)
    ui.label(testo_stato(stato, volantino.pagine.fallite)).mark("volantino-stato")
    if attende:
        ui.label(TESTO_ESTRAZIONE_IN_ATTESA).mark("volantino-attesa")
    if volantino.incluso:
        if volantino.riusate is not None:
            ui.label(testo_riusate(volantino.riusate)).mark("volantino-riusate")
        else:
            ui.label(testo_avanzamento(volantino.pagine)).mark("volantino-avanzamento")
        ui.label(f"Offerte salvate: {volantino.offerte}").mark("volantino-offerte")
        ui.label(f"Offerte abbinate ai tuoi gruppi: {volantino.abbinate}").mark(
            "volantino-abbinate"
        )
        scartate = testo_scartate(volantino.scartate)
        if scartate:
            ui.label(scartate).mark("volantino-scartate")
        if volantino.consumo is not None:
            c = volantino.consumo
            riga_consumo(c.modello, c.durata_s, c.costo_usd, marker="consumo-volantino")
    if volantino.pagine.senza_file:
        ui.label(testo_senza_file(volantino.pagine.senza_file, si_ricarica=si_ricarica)).mark(
            "volantino-senza-file"
        )
    if volantino.pagine.riprovabili and volantino.pagine.in_corso == 0:
        ui.button("Riprova le pagine fallite", on_click=riprova).mark("riprova-pagine")
    if volantino.incluso and stato is not StatoVolantino.IN_LAVORAZIONE:
        ui.button("Riabbina le offerte", on_click=riabbina).props("flat").mark("riabbina-offerte")

    with ui.dialog() as conferma, ui.card():
        ui.label("Eliminare il volantino con tutte le sue offerte?")
        with ui.row():
            ui.button("Elimina", on_click=elimina).props("color=negative").mark(
                "conferma-eliminazione"
            )
            ui.button("Annulla", on_click=conferma.close).props("flat")
    ui.button("Elimina volantino", on_click=conferma.open).props("flat color=negative").mark(
        "elimina-volantino"
    )


def registra(
    *,
    session_factory: FabbricaSessioni,
    storage: Storage,
    orologio: Orologio = orologio_utc,
    caricamento_acceso: bool = True,
) -> None:
    allarme = LetturaAllarme(session_factory, orologio)

    async def in_attesa(volantino: VolantinoLetto) -> bool:
        return stato_di(volantino) is StatoVolantino.IN_LAVORAZIONE and await allarme()

    @ui.page(PREFISSO_VOLANTINO + "{flyer_id}")
    async def pagina_volantino(flyer_id: str) -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        try:
            id_volantino = uuid.UUID(flyer_id)
        except ValueError:
            pagina_inesistente()
            return None
        try:
            letto = await volantino_letto(session_factory, user_id=user_id, flyer_id=id_volantino)
            attende = letto is not None and await in_attesa(letto)
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Prima lettura non riuscita: %s", type(errore).__name__)
            pagina_non_disponibile()
            return None
        if letto is None:
            pagina_inesistente()
            return None

        area = ui.column().mark("contenuto-volantino")
        mostrato = (letto, attende)
        timer: ui.timer | None = None

        async def ammessa(richiesta: Richiesta) -> bool:
            rifiutato = await verifica_ammissione(
                session_factory, user_id=user_id, richiesta=richiesta, adesso=orologio()
            )
            if rifiutato is not None:
                ui.notify(messaggio_rifiuto(rifiutato))
            return rifiutato is None

        async def riprova() -> None:
            # Le pagine fallite tornano in coda: `Job` già creati, che la quota demo ha già
            # contato (il conteggio è su `creato_il`); come «Riprova» e «Riabbina», solo i tetti
            # di spesa (code review, 9/12).
            if not await ammessa(SENZA_QUOTA):
                return
            n = await riprova_pagine_fallite(
                session_factory, user_id=user_id, flyer_id=id_volantino
            )
            ui.notify(f"Pagine di nuovo in coda: {n}")
            await aggiorna(forza=True)

        async def riabbina() -> None:
            if not await ammessa(SENZA_QUOTA):
                return
            accodato = await accoda_matching_se_finito(
                session_factory, user_id=user_id, flyer_id=id_volantino
            )
            ui.notify(
                "Riabbinamento delle offerte in coda" if accodato else "Riabbinamento già in coda"
            )

        async def elimina() -> None:
            file = await elimina_volantino(session_factory, user_id=user_id, flyer_id=id_volantino)
            if file is not None:
                await elimina_file(storage, file, job_id=id_volantino)
            ui.navigate.to(PERCORSO_VOLANTINI)

        def disegna(volantino: VolantinoLetto, attende: bool) -> None:
            area.clear()
            with area:
                mostra_volantino(
                    volantino,
                    riprova=riprova,
                    elimina=elimina,
                    riabbina=riabbina,
                    attende=attende,
                    si_ricarica=caricamento_acceso,
                )

        async def aggiorna(*, forza: bool = False) -> None:
            nonlocal mostrato, timer
            letto = await volantino_letto(session_factory, user_id=user_id, flyer_id=id_volantino)
            if letto is None:
                return
            attende = await in_attesa(letto)
            if forza or (letto, attende) != mostrato:
                mostrato = (letto, attende)
                disegna(letto, attende)
            in_corso = stato_di(letto) is StatoVolantino.IN_LAVORAZIONE
            if timer is not None and not in_corso:
                timer.cancel()
                timer = None
            elif timer is not None:
                timer.interval = intervallo_di_rilettura(attende)
            elif in_corso:
                timer = ui.timer(intervallo_di_rilettura(attende), aggiorna, immediate=False)

        disegna(letto, attende)
        if stato_di(letto) is StatoVolantino.IN_LAVORAZIONE:
            timer = ui.timer(intervallo_di_rilettura(attende), aggiorna, immediate=False)
        return None
