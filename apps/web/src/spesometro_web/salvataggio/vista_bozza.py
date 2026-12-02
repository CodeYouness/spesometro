"""La bozza di uno scontrino: ciò che il modello ha letto, da controllare e confermare.

Catena, data, ora, totale, righe (testo, quantità, prezzo, sconto) e sconti di scontrino, dalla
`estrazione_grezza` del `risultato` (già redatta) passata per lo schema `Scontrino` del dominio.
La discrepanza è quella di `discrepanza_somma_totale`, in evidenza se diversa da zero. Data o ora
mancanti si vedono come mancanti, mai dedotte. Il browser non riceve mai un URL del bucket.

Punti di aggancio: `mostra_bozza` riceve un `ContestoBozza` con le dipendenze della pagina e
`aggiorna`, che rilegge il `Job` e ridisegna la pagina (per esempio dopo conferma o scarto).
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal
from typing import Any

from nicegui import ui
from spesometro_core import Catena, Scontrino, discrepanza_somma_totale
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.conferma import Bloccata, conferma_bozza
from spesometro_web.storage import Storage

MANCANTE = "mancante"
AVVISO_CONFERMA_CON_DISCREPANZA = (
    "La somma non torna: confermando, lo scontrino si salva con la discrepanza."
)

NOMI_CATENA = {
    Catena.LIDL: "Lidl",
    Catena.EUROSPIN: "Eurospin",
    Catena.COOP: "Coop",
    Catena.ALTRA: "Altra catena",
}


@dataclass(frozen=True)
class ContestoBozza:
    """Ciò che serve alle azioni sulla bozza: dipendenze della pagina, utente, `Job`."""

    session_factory: FabbricaSessioni
    storage: Storage
    orologio: Orologio
    user_id: uuid.UUID
    job_id: uuid.UUID
    # Rilegge il `Job` e ridisegna la pagina con il suo stato ed esito.
    aggiorna: Callable[[], Awaitable[None]]


def scontrino_della_bozza(risultato: Mapping[str, Any]) -> Scontrino:
    """Lo `Scontrino` estratto: l'`estrazione_grezza` passa per lo schema del dominio."""
    return Scontrino.model_validate(risultato["estrazione_grezza"])


def euro(importo: Decimal) -> str:
    return f"{importo:.2f}".replace(".", ",") + " €"


def numero(valore: Decimal) -> str:
    return str(valore).replace(".", ",")


def testo_data(valore: date | None) -> str:
    return MANCANTE if valore is None else valore.strftime("%d/%m/%Y")


def testo_ora(valore: time | None) -> str:
    return MANCANTE if valore is None else valore.strftime("%H:%M")


def testo_discrepanza(discrepanza: Decimal) -> str | None:
    """L'avviso se la somma non torna, con l'importo e il segno; `None` se torna al centesimo."""
    if discrepanza == 0:
        return None
    segno = "+" if discrepanza > 0 else "-"
    return (
        f"Discrepanza di {segno}{euro(abs(discrepanza))}: "
        "la somma delle righe non torna con il totale."
    )


def mostra_bozza(risultato: Mapping[str, Any], contesto: ContestoBozza) -> None:
    """Disegna la bozza nel contenitore corrente. `contesto` è per le azioni (conferma, scarto)."""
    scontrino = scontrino_della_bozza(risultato)
    with ui.column().mark("bozza"):
        ui.label("Bozza da confermare").classes("text-xl")
        ui.label(f"Catena: {NOMI_CATENA[scontrino.catena]}").mark("bozza-catena")
        ui.label(f"Data: {testo_data(scontrino.data)}").mark("bozza-data")
        ui.label(f"Ora: {testo_ora(scontrino.ora)}").mark("bozza-ora")
        ui.label(f"Totale: {euro(scontrino.totale)}").mark("bozza-totale")

        ui.label("Righe").classes("text-lg")
        for riga in scontrino.righe:
            with ui.row().mark("bozza-riga"):
                ui.label(riga.testo_grezzo)
                ui.label(f"quantità {numero(riga.quantita)}")
                ui.label(f"prezzo {euro(riga.prezzo)}")
                ui.label(f"sconto {euro(riga.sconto)}")

        if scontrino.sconti_scontrino:
            ui.label("Sconti di scontrino").classes("text-lg")
            for sconto in scontrino.sconti_scontrino:
                with ui.row().mark("bozza-sconto"):
                    ui.label(sconto.descrizione)
                    ui.label(euro(sconto.importo))

        avviso = testo_discrepanza(discrepanza_somma_totale(scontrino))
        if avviso is not None:
            ui.label(avviso).classes("text-negative text-bold").mark("bozza-discrepanza")

        _azione_conferma(scontrino, contesto, con_discrepanza=avviso is not None)


def _azione_conferma(
    scontrino: Scontrino, contesto: ContestoBozza, *, con_discrepanza: bool
) -> None:
    """Il pulsante di conferma: la bozza così com'è diventa un `Receipt`.

    Una discrepanza residua non blocca: l'avviso sta accanto al pulsante, visibile prima e al
    momento della conferma. Data o ora mancanti bloccano: la pagina dice cosa manca. Dopo la
    conferma `contesto.aggiorna()` ridisegna la pagina con l'esito.
    """
    if con_discrepanza:
        ui.label(AVVISO_CONFERMA_CON_DISCREPANZA).classes("text-warning").mark("avviso-conferma")
    bloccata = ui.label().classes("text-negative").mark("conferma-bloccata")
    bloccata.visible = False

    async def conferma() -> None:
        # Nessun `except`: un errore lo gestisce NiceGUI; `CancelledError` si propaga.
        pulsante.disable()
        esito = await conferma_bozza(
            contesto.session_factory,
            contesto.storage,
            user_id=contesto.user_id,
            job_id=contesto.job_id,
            scontrino=scontrino,
        )
        if isinstance(esito, Bloccata):
            bloccata.text = esito.messaggio
            bloccata.visible = True
            pulsante.enable()
            return
        await contesto.aggiorna()

    pulsante = ui.button("Conferma", on_click=conferma).mark("conferma")
