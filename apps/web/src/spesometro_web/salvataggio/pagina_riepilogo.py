"""Il riepilogo di uno scontrino salvato: che cosa se ne è ricavato (S6-2).

Ci si arriva dalla conferma e da «I tuoi scontrini». Finché i prodotti si stanno riconoscendo
lo dice e rilegge ogni 3 secondi, per 5 minuti al più; poi mostra le offerte di questa settimana
su quei prodotti, coi cartellini della home. Solo letture: nessun modello, nessun `Job`.

Selettori: `riepilogo`, `riepilogo-scontrino`, `riepilogo-stato`, `riepilogo-primo`,
`link-tutti-gli-scontrini`, `link-vai-alla-home`.
"""

import logging
import uuid
from dataclasses import dataclass
from enum import Enum, auto

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from spesometro_core.verdetto import offerte_per_la_home
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.scontrini import RiepilogoScontrino, riepilogo_scontrino
from spesometro_db.verdetti import OffertaConVerdetto, offerte_con_verdetto
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.cornice import HOME, OFFERTE, SCONTRINI, cornice
from spesometro_web.inesistente import pagina_inesistente, pagina_non_disponibile
from spesometro_web.matching.riprova import ultimo_matching_fallito
from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.letture import abbinamento_in_corso
from spesometro_web.salvataggio.vista_bozza import (
    PREFISSO_RIEPILOGO,
    euro,
    testo_catena_e_data,
)
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import titolo

log = logging.getLogger(__name__)

INTERVALLO_S = 3.0
RILETTURE_MASSIME = 100
OFFERTE_NEL_RIEPILOGO = 5
TESTO_IN_CORSO = (
    "Sto riconoscendo i prodotti. Ci vuole circa mezzo minuto. Puoi anche chiudere: continuo da "
    "solo."
)
TESTO_TROPPO_TEMPO = (
    "Ci sto mettendo più del solito. Torna tra qualche minuto: lo trovi in «I tuoi scontrini»."
)
TESTO_FALLITO = "Non sono riuscito a riconoscere i prodotti. Riprova dalla home."
TESTO_NESSUNA_OFFERTA = "Questa settimana nessuna offerta su questi prodotti."
TESTO_OFFERTE_NON_LETTE = "Le offerte non si possono leggere ora: riprova tra poco."
TESTO_PRIMO = (
    "Al prossimo scontrino comincio a dirti se un'offerta conviene rispetto a quanto paghi tu."
)


class Fase(Enum):
    IN_CORSO = auto()
    FALLITO = auto()
    FINITO = auto()


@dataclass(frozen=True, slots=True)
class StatoRiepilogo:
    scontrino: RiepilogoScontrino
    fase: Fase
    # Le offerte valide sui gruppi dello scontrino; `None` se non si sono potute leggere.
    offerte: list[OffertaConVerdetto] | None = None


def testo_scontrino_salvato(scontrino: RiepilogoScontrino) -> str:
    """«Lidl · 28/12/2026, 18:42 · 23 prodotti · 41,80 €»."""
    prodotti = "1 prodotto" if scontrino.prodotti == 1 else f"{scontrino.prodotti} prodotti"
    quando = testo_catena_e_data(scontrino.catena, scontrino.data_ora)
    return f"{quando} · {prodotti} · {euro(scontrino.totale)}"


def testo_in_offerta(
    scontrino: RiepilogoScontrino, offerte: list[OffertaConVerdetto] | None
) -> str:
    """Quanti prodotti dello scontrino hanno un'offerta: tutti, anche quelli che sotto non si
    vedono perché l'offerta non conviene."""
    if offerte is None:
        return TESTO_OFFERTE_NON_LETTE
    in_offerta = {o.offerta.group_id for o in offerte}
    quanti = sum(gruppo in in_offerta for gruppo in scontrino.gruppi)
    if quanti == 0:
        return TESTO_NESSUNA_OFFERTA
    if quanti == 1:
        return "1 di questi prodotti è in offerta questa settimana."
    return f"{quanti} di questi prodotti sono in offerta questa settimana."


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    # Import qui: il pacchetto dei volantini importa il worker dal pacchetto del salvataggio.
    from spesometro_web.volantini.home import mostra_offerte_home

    async def leggi(user_id: uuid.UUID, receipt_id: uuid.UUID) -> StatoRiepilogo | None:
        # Prima il lavoro, poi lo scontrino: finito l'uno, l'altro è già aggiornato.
        in_corso = await abbinamento_in_corso(
            session_factory, user_id=user_id, receipt_id=receipt_id
        )
        async with session_factory() as session:
            scontrino = await riepilogo_scontrino(session, user_id=user_id, receipt_id=receipt_id)
            if scontrino is None:
                return None
            if in_corso:
                return StatoRiepilogo(scontrino, Fase.IN_CORSO)
            # Senza righe da riconoscere la home non offre «Riprova»: non c'è niente da rifare.
            if scontrino.da_riconoscere and await ultimo_matching_fallito(
                session, user_id=user_id, receipt_id=receipt_id
            ):
                return StatoRiepilogo(scontrino, Fase.FALLITO)
        try:
            tutte = await offerte_con_verdetto(
                session_factory, user_id=user_id, oggi=oggi_in_italia(orologio())
            )
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Offerte del riepilogo non lette: %s", type(errore).__name__)
            return StatoRiepilogo(scontrino, Fase.FINITO)
        gruppi = set(scontrino.gruppi)
        return StatoRiepilogo(
            scontrino, Fase.FINITO, [o for o in tutte if o.offerta.group_id in gruppi]
        )

    def disegna(stato: StatoRiepilogo) -> None:
        ui.label(testo_scontrino_salvato(stato.scontrino)).mark("riepilogo-scontrino")
        if stato.fase is Fase.IN_CORSO:
            ui.label(TESTO_IN_CORSO).props('role="status"').mark("riepilogo-stato")
            return
        if stato.fase is Fase.FALLITO:
            ui.label(TESTO_FALLITO).classes("text-negative").mark("riepilogo-stato")
            return
        ui.label(testo_in_offerta(stato.scontrino, stato.offerte)).mark("riepilogo-stato")
        scelte = offerte_per_la_home(
            stato.offerte or [],
            verdetto_di=lambda o: o.verdetto,
            sconto_di=lambda o: o.offerta.sconto_dichiarato,
            massimo=OFFERTE_NEL_RIEPILOGO,
        )
        if scelte:
            mostra_offerte_home(scelte)
        elif stato.offerte:
            ui.link("Tutte le offerte", OFFERTE).mark("link-tutte-le-offerte")
        if stato.scontrino.primo:
            ui.label(TESTO_PRIMO).mark("riepilogo-primo")

    @ui.page(PREFISSO_RIEPILOGO + "{receipt_id}")
    async def riepilogo(receipt_id: str) -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        try:
            id_scontrino = uuid.UUID(receipt_id)
        except ValueError:
            pagina_inesistente()
            return None
        try:
            stato = await leggi(user_id, id_scontrino)
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Riepilogo non letto: %s", type(errore).__name__)
            pagina_non_disponibile()
            return None
        if stato is None:
            pagina_inesistente()
            return None

        titolo("Scontrino salvato.")
        area = ui.column().classes("w-full gap-4").mark("riepilogo")
        with area:
            disegna(stato)
        with ui.row().classes("gap-6"):
            ui.link("Tutti i tuoi scontrini", SCONTRINI).mark("link-tutti-gli-scontrini")
            ui.link("Vai alla home", HOME).mark("link-vai-alla-home")
        if stato.fase is not Fase.IN_CORSO:
            return None

        riletture = 0

        async def rileggi() -> None:
            nonlocal riletture
            riletture += 1
            try:
                letto = await leggi(user_id, id_scontrino)
            except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
                log.warning("Riepilogo non riletto: %s", type(errore).__name__)
                letto = stato  # si riprova al prossimo giro
            finito = letto is None or letto.fase is not Fase.IN_CORSO
            if not finito and riletture < RILETTURE_MASSIME:
                return
            timer.cancel()
            if letto is None:
                ui.navigate.reload()  # eliminato nel frattempo: lo dice la pagina
                return
            area.clear()
            with area:
                if finito:
                    disegna(letto)
                else:
                    ui.label(testo_scontrino_salvato(stato.scontrino)).mark("riepilogo-scontrino")
                    ui.label(TESTO_TROPPO_TEMPO).mark("riepilogo-stato")

        timer = ui.timer(INTERVALLO_S, rileggi, immediate=False)
        return None
