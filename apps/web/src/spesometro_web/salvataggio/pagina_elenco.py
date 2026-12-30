"""«I tuoi scontrini» (`/scontrini`): in corso e salvati (S6-2).

«In corso» sono i `Job` di estrazione (`lavori_in_elenco`): in lettura, da confermare coi giorni
che restano, non letti, scaduti; ogni riga porta alla pagina del `Job`. «Salvati» sono i
`Receipt`, 50 alla volta; ogni riga porta al riepilogo. In cima i due tasti della foto.

Selettori: `lavori`, `lavoro-<id>`, `salvati`, `salvato-<id>`, `mostra-altri`, `elenco-vuoto`.
"""

import logging
import uuid
from collections.abc import Sequence

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.scontrini import SCONTRINI_PER_VOLTA, ScontrinoInElenco, scontrini_salvati
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.cornice import cornice
from spesometro_web.inesistente import pagina_non_disponibile
from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.foto import Ricezione, etichetta_esito, ingresso_foto, tasti_foto
from spesometro_web.salvataggio.letture import LavoroInElenco, lavori_in_elenco
from spesometro_web.salvataggio.pagina_caricamento import MESSAGGIO_SPENTO
from spesometro_web.salvataggio.pagina_job import percorso_job
from spesometro_web.salvataggio.testi_elenco import testo_stato
from spesometro_web.salvataggio.vista_bozza import (
    MESSAGGIO_NON_LETTO,
    NOMI_CATENA,
    euro,
    percorso_riepilogo,
    scontrino_della_bozza,
    testo_data,
)
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import link_azione, titolo, titolo_sezione

log = logging.getLogger(__name__)

PERCORSO_SCONTRINI = "/scontrini"
TESTO_VUOTO = "Nessuno scontrino ancora. Fai la prima foto: bastano due tocchi."
TESTO_SENZA_DATA = "data da scrivere"
TESTO_SENZA_BOZZA = "Scontrino"


def _riga(
    destinazione: str, marker: str, *, catena: str, data: str, stato: str, totale: str
) -> None:
    with (
        ui.link(target=destinazione)
        .classes("sc-registro-riga sc-riga-scontrino sc-riga-link")
        .mark(marker)
    ):
        ui.label(catena).classes("font-semibold")
        ui.label(data).classes("sc-mono sc-destra")
        ui.label(stato).classes("text-sm sc-secondario")
        ui.label(totale).classes("sc-mono sc-destra")


def _riga_lavoro(lavoro: LavoroInElenco, stato: str) -> None:
    """Data, catena e totale vengono dalla bozza; senza bozza, il giorno della foto."""
    catena, data, totale = TESTO_SENZA_BOZZA, testo_data(oggi_in_italia(lavoro.creato_il)), ""
    if lavoro.risultato is not None:
        scontrino = scontrino_della_bozza(lavoro.risultato)
        catena, totale = NOMI_CATENA[scontrino.catena], euro(scontrino.totale)
        data = TESTO_SENZA_DATA if scontrino.data is None else testo_data(scontrino.data)
    _riga(
        percorso_job(lavoro.id),
        f"lavoro-{lavoro.id}",
        catena=catena,
        data=data,
        stato=stato,
        totale=totale,
    )


def _riga_salvata(scontrino: ScontrinoInElenco) -> None:
    _riga(
        percorso_riepilogo(scontrino.id),
        f"salvato-{scontrino.id}",
        catena=NOMI_CATENA[scontrino.catena],
        data=testo_data(scontrino.data_ora.date()),
        stato="Salvato",
        totale=euro(scontrino.totale),
    )


def registra(
    *,
    session_factory: FabbricaSessioni,
    orologio: Orologio,
    ricevi: Ricezione,
    caricamento_acceso: bool = True,
) -> None:
    async def leggi_salvati(
        user_id: uuid.UUID, prima_di: ScontrinoInElenco | None = None
    ) -> tuple[Sequence[ScontrinoInElenco], bool]:
        """I prossimi da mostrare, e se dopo ce ne sono altri."""
        async with session_factory() as session:
            letti = await scontrini_salvati(
                session, user_id=user_id, limite=SCONTRINI_PER_VOLTA + 1, prima_di=prima_di
            )
        return letti[:SCONTRINI_PER_VOLTA], len(letti) > SCONTRINI_PER_VOLTA

    def mostra_salvati(
        user_id: uuid.UUID, salvati: Sequence[ScontrinoInElenco], ce_ne_sono_altri: bool
    ) -> None:
        ultimo = salvati[-1]

        async def altri() -> None:
            nonlocal ultimo
            tasto.disable()  # un secondo tocco leggerebbe gli stessi
            try:
                nuovi, ancora = await leggi_salvati(user_id, ultimo)
            except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
                log.warning("Scontrini successivi non letti: %s", type(errore).__name__)
                ui.notify(MESSAGGIO_NON_LETTO, type="negative")
                return
            finally:
                tasto.enable()
            with elenco:
                for scontrino in nuovi:
                    _riga_salvata(scontrino)
            ultimo = nuovi[-1] if nuovi else ultimo
            tasto.set_visibility(ancora)

        titolo_sezione("Salvati")
        elenco = ui.element("div").classes("sc-carta").mark("salvati")
        with elenco:
            for scontrino in salvati:
                _riga_salvata(scontrino)
        tasto = link_azione("Mostra altri", altri).mark("mostra-altri")
        tasto.set_visibility(ce_ne_sono_altri)

    @ui.page(PERCORSO_SCONTRINI)
    async def scontrini() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        adesso = orologio()
        try:
            lavori = await lavori_in_elenco(session_factory, user_id=user_id, adesso=adesso)
            salvati, altri = await leggi_salvati(user_id)
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Scontrini non letti: %s", type(errore).__name__)
            pagina_non_disponibile()
            return None

        titolo("I tuoi scontrini")
        if caricamento_acceso:
            tasti_foto(ingresso_foto(user_id, ricevi=ricevi, mostra=etichetta_esito()))
        else:
            ui.label(MESSAGGIO_SPENTO).mark("caricamento-spento")
        if not lavori and not salvati:
            ui.label(TESTO_VUOTO).mark("elenco-vuoto")
        if lavori:
            titolo_sezione("In corso")
            with ui.element("div").classes("sc-carta").mark("lavori"):
                for lavoro in lavori:
                    _riga_lavoro(lavoro, testo_stato(lavoro, adesso))
        if salvati:
            mostra_salvati(user_id, salvati, altri)
        return None
