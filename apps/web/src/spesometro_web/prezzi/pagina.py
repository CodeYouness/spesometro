"""Pagina `/prezzi`: di quanto sono cambiati i prezzi di ciò che l'utente compra (ADR 0043).

Utente dalla sessione e mai dall'URL; sola lettura, calcolata all'apertura. Con abbastanza dati la
percentuale nel titolo, le stesse cose in euro, periodi, copertura e confidenza; sotto soglia
solo i confronti; con lo storico corto la data del primo confronto possibile. Col database giù un
messaggio, non un errore. Testi in `testi.py`.

Selettori: `prezzi` (registro), `prezzi-vuoto`, `prezzi-non-disponibile`, `storico-corto`,
`grafico`, `sotto-soglia`, `paniere`, `senza-stagione`, `periodi`, `copertura`, `nessun-confronto`,
`gruppo-<id>`, `da-controllare`, `non-rivisto` (badge), `come-si-calcola`.
"""

import logging

from nicegui import ui
from spesometro_core.indice_prezzi import (
    AndamentoPrezzi,
    Confronto,
    GruppoConfrontato,
    StoricoCorto,
)
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.indice_prezzi import andamento_dell_utente
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.cornice import PREZZI, cornice
from spesometro_web.orologio import Orologio
from spesometro_web.prezzi import testi
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import confidenza, etichetta, segno, titolo
from spesometro_web.stile.verdetto import percentuale

log = logging.getLogger(__name__)

PERCORSO_PREZZI = PREZZI

# Non `Exception`: `CancelledError` e gli errori di programma salgono.
_ERRORI_DELLA_PAGINA = (SQLAlchemyError, OSError, ArithmeticError, ValueError)


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_PREZZI)
    async def pagina_prezzi() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        etichetta("Prezzi · dai tuoi scontrini")
        try:
            andamento = await andamento_dell_utente(
                session_factory, user_id=user_id, oggi=oggi_in_italia(orologio())
            )
        except _ERRORI_DELLA_PAGINA as errore:
            # Solo il tipo: il messaggio potrebbe portare righe degli scontrini.
            log.warning("Prezzi non letti: %s", type(errore).__name__)
            titolo(testi.TITOLO)
            ui.label(testi.TESTO_NON_DISPONIBILE).mark("prezzi-non-disponibile")
            return None
        if andamento is None:
            titolo(testi.TITOLO)
            ui.label(testi.TESTO_VUOTO).mark("prezzi-vuoto")
        elif isinstance(andamento, StoricoCorto):
            titolo(testi.TITOLO)
            ui.label(testi.testo_storico_corto(andamento)).classes("sc-prosa").mark("storico-corto")
        else:
            _mostra_andamento(andamento)
        ui.label(testi.COME_SI_CALCOLA).classes("sc-prosa sc-secondario").mark("come-si-calcola")
        return None


def _mostra_andamento(andamento: AndamentoPrezzi) -> None:
    titolo(testi.titolo_prezzi(andamento))
    _mostra_grafico(andamento)
    paniere = testi.testo_paniere(andamento)
    if paniere is None:
        ui.label(testi.testo_sotto_soglia(andamento)).classes("sc-prosa").mark("sotto-soglia")
    else:
        ui.label(paniere).classes("sc-prosa").mark("paniere")
    senza_stagione = testi.testo_senza_stagione(andamento)
    if senza_stagione is not None:
        ui.label(senza_stagione).classes("sc-prosa").mark("senza-stagione")
    with ui.column().classes("gap-1"):
        ui.label(testi.testo_periodi(andamento)).classes("sc-mono sc-secondario").mark("periodi")
        if andamento.indice is not None:
            with ui.row().classes("items-center gap-x-4 gap-y-1"):
                ui.label(testi.testo_copertura(andamento)).classes("sc-mono sc-secondario").mark(
                    "copertura"
                )
                livello = andamento.indice.livello_confidenza.value
                confidenza(livello, f"confidenza {livello}")
    if andamento.gruppi:
        with ui.element("div").classes("sc-carta sc-registro w-full").mark("prezzi"):
            for nome, gruppi in testi.sezioni(andamento.gruppi):
                _intestazione(nome, len(gruppi))
                for gruppo in gruppi:
                    _mostra_gruppo(gruppo)
    elif not andamento.da_controllare:
        ui.label(testi.TESTO_NESSUN_CONFRONTO).mark("nessun-confronto")
    if andamento.da_controllare:
        _mostra_da_controllare(andamento.da_controllare)


def _mostra_grafico(andamento: AndamentoPrezzi) -> None:
    """La lettura più semplice: una barra con le voci aumentate, uguali e calate."""
    parti = testi.parti_del_grafico(andamento)
    if not parti:
        return
    with ui.column().classes("w-full gap-2").mark("grafico"):
        descrizione = testi.descrizione_del_grafico(parti)
        with (
            ui.element("div")
            .classes("sc-barra-prezzi")
            .props(f'role="img" aria-label="{descrizione}"')
        ):
            for parte in parti:
                ui.element("div").classes(f"sc-parte-{parte.segno.value}").style(
                    f"flex-grow: {parte.voci}"
                )
        with ui.row().classes("items-center gap-x-5 gap-y-1"):
            for parte in parti:
                with ui.row().classes("items-center no-wrap gap-2"):
                    segno(parte.segno)
                    ui.label(parte.testo).classes("font-medium")
        ui.label(testi.testo_del_grafico(andamento)).classes("sc-secondario")


def _intestazione(nome: str, quanti: int) -> None:
    with ui.element("div").classes("sc-intestazione"):
        ui.label(nome.upper()).classes("sc-catena")
        etichetta(str(quanti))


def _mostra_gruppo(gruppo: GruppoConfrontato) -> None:
    variazione = gruppo.paniere.variazione
    with (
        ui.element("div")
        .classes("sc-registro-riga sc-riga-prezzi")
        .mark(f"gruppo-{gruppo.group_id}")
    ):
        with ui.column().classes("gap-0 min-w-0"):
            with ui.row().classes("items-center gap-x-3 gap-y-1"):
                ui.label(gruppo.nome).classes("font-medium")
                if gruppo.non_rivisto:
                    badge_non_rivisto()
            for confronto in gruppo.confronti:
                _mostra_confronto(confronto)
        with ui.column().classes("gap-0 items-end sc-destra"):
            with ui.row().classes("items-center no-wrap gap-2"):
                segno(testi.segno_della_variazione(variazione))
                ui.label(percentuale(variazione)).classes("sc-prezzo-riga")
            ui.label(testi.testo_differenza(gruppo)).classes("sc-mono sc-secondario")


def _mostra_confronto(confronto: Confronto) -> None:
    """Prodotto, catena e prezzi; sul telefono va a capo tra il nome e i prezzi, mai dentro."""
    with ui.row().classes("gap-x-3 gap-y-0 sc-mono sc-secondario"):
        ui.label(confronto.prodotto.nome)
        ui.label(testi.testo_confronto(confronto)).classes("whitespace-nowrap")


def _mostra_da_controllare(confronti: tuple[Confronto, ...]) -> None:
    with ui.element("div").classes("sc-carta-tratteggiata sc-registro").mark("da-controllare"):
        _intestazione(testi.TESTO_DA_CONTROLLARE, len(confronti))
        ui.label(testi.SPIEGAZIONE_DA_CONTROLLARE).classes("sc-registro-riga sc-secondario")
        for confronto in confronti:
            with ui.element("div").classes("sc-registro-riga"):
                _mostra_confronto(confronto)
