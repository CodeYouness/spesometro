"""Pagina `/volantini/preparazione/<job_id>`: attesa della preparazione, poi la testata.

Finché il `Job` è in corso un timer lo rilegge e ridisegna la pagina. Con la testata da
confermare: campi modificabili (catena, insegna, validità, tipo, `incluso`, URL di origine),
numero di pagine e costo stimato; «Conferma» passa da `leggi_conferma`, dai guardrail (ADR
0030: un `Job` per pagina, col suo costo previsto, se incluso; nessuno se le
offerte si riusano da una lettura già fatta da un altro account, ADR 0036; non conta come
caricamento) e da `conferma_testata`,
«Scarta» chiude la preparazione e toglie i file. Una preparazione di un altro utente o
inesistente risponde come una pagina che non esiste.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from nicegui import ui
from spesometro_core import Catena, StatoJob, TipoVolantino
from spesometro_core.guardrail import conferma_volantino, messaggio_rifiuto
from spesometro_core.testata_volantino import (
    CATENE_AMMESSE,
    TestataConfermata,
    costo_stimato,
    incluso_proposto,
    leggi_conferma,
)
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import (
    CHIAVE_FLYER_ID,
    Confermato,
    EsitoPreparazione,
    GiaSalvato,
    PreparazioneLetta,
    conferma_testata,
    preparazione_letta,
    riuso_previsto,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.guardrail import (
    INTERVALLO_IN_ATTESA_S,
    SENZA_QUOTA,
    LetturaAllarme,
    verifica_ammissione,
)
from spesometro_web.inesistente import pagina_inesistente, pagina_non_disponibile
from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo_sezione
from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import elimina_file
from spesometro_web.volantini.pagina_caricamento import PREFISSO_PREPARAZIONE
from spesometro_web.volantini.scarto import scarta_preparazione
from spesometro_web.volantini.testi import (
    NOMI_TIPO,
    nome_catena,
    testo_costo,
    testo_validita,
)

log = logging.getLogger(__name__)

PREFISSO_VOLANTINO = "/volantini/"
INTERVALLO_AGGIORNAMENTO_S = 1.0
IN_CORSO = frozenset({StatoJob.PENDING.value, StatoJob.RUNNING.value})

MESSAGGI_STATO = {
    StatoJob.PENDING.value: "Preparazione in attesa",
    StatoJob.RUNNING.value: "Preparazione in corso",
    StatoJob.FAILED.value: "Preparazione non riuscita: riprova il caricamento.",
}
MESSAGGI_ESITO = {
    EsitoPreparazione.SCARTATA.value: "Preparazione scartata.",
    EsitoPreparazione.SCADUTA.value: "Preparazione scaduta: non confermata entro 7 giorni.",
    EsitoPreparazione.CONFERMATA.value: "Testata confermata.",
}


def percorso_volantino(flyer_id: object) -> str:
    return f"{PREFISSO_VOLANTINO}{flyer_id}"


def messaggio_preparazione(preparazione: PreparazioneLetta) -> str | None:
    """Il messaggio della pagina; `None` quando va mostrata la testata da confermare."""
    if preparazione.stato != StatoJob.DONE.value:
        return MESSAGGI_STATO.get(preparazione.stato, preparazione.stato)
    esito = preparazione.esito
    if esito == EsitoPreparazione.DA_CONFERMARE.value:
        return None
    if esito == EsitoPreparazione.RESPINTA.value:
        motivo = (preparazione.risultato or {}).get("motivo") or "file non accettato"
        return f"Volantino respinto: {motivo}."
    return MESSAGGI_ESITO.get(esito or "", "Preparazione chiusa.")


@dataclass
class ModuloTestata:
    """I valori dei campi; un input svuotato vale `''` (NiceGUI 4.0)."""

    catena: str = ""
    insegna: str = ""
    validita_da: str = ""
    validita_a: str = ""
    tipo: str = TipoVolantino.SETTIMANALE.value
    incluso: bool = True
    url_origine: str = ""

    @classmethod
    def dalla_proposta(cls, proposta: dict[str, Any] | None) -> "ModuloTestata":
        """I campi dalla testata proposta dal modello (forma di `TestataProposta`); vuoti se
        manca. `incluso` proposto falso per una Coop di un'altra insegna."""
        p = proposta or {}
        catena = p.get("catena") or ""
        insegna = p.get("insegna") or ""
        try:
            scelta: Catena | None = Catena(catena) if catena else None
        except ValueError:
            scelta = None
        return cls(
            catena=catena,
            insegna=insegna,
            validita_da=p.get("validita_da") or "",
            validita_a=p.get("validita_a") or "",
            tipo=p.get("tipo") or TipoVolantino.SETTIMANALE.value,
            incluso=incluso_proposto(scelta, insegna or None),
        )

    def leggi(self) -> TestataConfermata | str:
        return leggi_conferma(
            catena=self.catena,
            insegna=self.insegna,
            validita_da=self.validita_da,
            validita_a=self.validita_a,
            tipo=self.tipo,
            incluso=self.incluso,
            url_origine=self.url_origine,
        )


def registra(
    *, session_factory: FabbricaSessioni, storage: Storage, orologio: Orologio = orologio_utc
) -> None:
    allarme = LetturaAllarme(session_factory, orologio)

    async def intervallo(preparazione: PreparazioneLetta) -> float:
        """Ogni quanto rileggere: di rado mentre la coda aspetta l'allarme di spesa."""
        attende = preparazione.stato == StatoJob.PENDING.value and await allarme()
        return INTERVALLO_IN_ATTESA_S if attende else INTERVALLO_AGGIORNAMENTO_S

    @ui.page(PREFISSO_PREPARAZIONE + "{job_id}")
    async def pagina_preparazione(job_id: str) -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        try:
            id_job = uuid.UUID(job_id)
        except ValueError:
            pagina_inesistente()
            return None
        try:
            letta = await preparazione_letta(session_factory, user_id=user_id, job_id=id_job)
            ogni_s = INTERVALLO_AGGIORNAMENTO_S if letta is None else await intervallo(letta)
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Prima lettura non riuscita: %s", type(errore).__name__)
            pagina_non_disponibile()
            return None
        if letta is None:
            pagina_inesistente()
            return None

        area = ui.column().mark("contenuto-preparazione")
        mostrata = letta
        timer: ui.timer | None = None

        def disegna(preparazione: PreparazioneLetta) -> None:
            area.clear()
            with area:
                messaggio = messaggio_preparazione(preparazione)
                if messaggio is not None:
                    ui.label(messaggio).mark("stato-preparazione")
                    flyer = (preparazione.risultato or {}).get(CHIAVE_FLYER_ID)
                    if preparazione.esito == EsitoPreparazione.CONFERMATA.value and flyer:
                        ui.link("Vai al volantino", percorso_volantino(flyer)).mark(
                            "link-volantino"
                        )
                    return
                _testata(preparazione)

        def _testata(preparazione: PreparazioneLetta) -> None:
            risultato = preparazione.risultato or {}
            modulo = ModuloTestata.dalla_proposta(risultato.get("testata"))
            pagine = int(risultato.get("numero_pagine") or 0)
            titolo_sezione("Conferma la testata del volantino")
            if risultato.get("testata") is None:
                ui.label("Testata non proposta: compila i campi.").mark("testata-vuota")
            ui.label(f"Pagine: {pagine}").mark("numero-pagine")
            ui.label(f"Costo stimato dell'estrazione: {testo_costo(costo_stimato(pagine))}").mark(
                "costo-stimato"
            )
            ui.select(
                {c.value: NOMI_CATENA[c] for c in (*CATENE_AMMESSE, Catena.ALTRA)},
                label="Catena",
            ).bind_value(modulo, "catena").mark("campo-catena")
            ui.input("Insegna").bind_value(modulo, "insegna").mark("campo-insegna")
            ui.date_input("Valido dal").bind_value(modulo, "validita_da").mark("campo-validita-da")
            ui.date_input("Valido al").bind_value(modulo, "validita_a").mark("campo-validita-a")
            ui.select({t.value: NOMI_TIPO[t] for t in TipoVolantino}, label="Tipo").bind_value(
                modulo, "tipo"
            ).mark("campo-tipo")
            ui.checkbox("Incluso: estrai le offerte").bind_value(modulo, "incluso").mark(
                "campo-incluso"
            )
            ui.input("URL di origine (facoltativo)").bind_value(modulo, "url_origine").mark(
                "campo-url"
            )
            errore = ui.label("").classes("text-negative").mark("errore-testata")

            async def conferma() -> None:
                testata = modulo.leggi()
                if isinstance(testata, str):
                    errore.set_text(testata)
                    return
                if testata.incluso and pagine > 0:
                    # Un `Job` di pagina ciascuna: un volantino che sforerebbe la quota del giorno
                    # o il tetto è respinto qui, invece di restare a metà. Con le offerte riusate
                    # (ADR 0036) nessun `Job` di pagina: solo i tetti di spesa, per il matching.
                    riuso = await riuso_previsto(
                        session_factory, user_id=user_id, job_id=id_job, testata=testata
                    )
                    rifiutato = await verifica_ammissione(
                        session_factory,
                        user_id=user_id,
                        richiesta=SENZA_QUOTA if riuso else conferma_volantino(pagine),
                        adesso=orologio(),
                    )
                    if rifiutato is not None:
                        errore.set_text(messaggio_rifiuto(rifiutato))
                        return
                esito = await conferma_testata(
                    session_factory, user_id=user_id, job_id=id_job, testata=testata
                )
                match esito:
                    case Confermato(flyer_id, da_eliminare):
                        await elimina_file(storage, da_eliminare, job_id=id_job)
                        ui.navigate.to(percorso_volantino(flyer_id))
                    case GiaSalvato(v):
                        errore.set_text(
                            f"Volantino già salvato: {nome_catena(v.catena)}, "
                            f"{testo_validita(v.validita_da, v.validita_a)}."
                        )
                    case _:
                        await aggiorna()

            async def scarta() -> None:
                await scarta_preparazione(session_factory, storage, user_id=user_id, job_id=id_job)
                await aggiorna()

            with ui.row():
                ui.button("Conferma", on_click=conferma).mark("conferma-testata")
                ui.button("Scarta", on_click=scarta).props("flat").mark("scarta-preparazione")

        async def aggiorna() -> None:
            nonlocal mostrata
            letta = await preparazione_letta(session_factory, user_id=user_id, job_id=id_job)
            if letta is None:
                return
            if letta != mostrata:
                mostrata = letta
                disegna(letta)
            if timer is not None:
                if letta.stato not in IN_CORSO:
                    timer.cancel()
                else:
                    timer.interval = await intervallo(letta)

        disegna(letta)
        if letta.stato in IN_CORSO:
            timer = ui.timer(ogni_s, aggiorna, immediate=False)
        return None
