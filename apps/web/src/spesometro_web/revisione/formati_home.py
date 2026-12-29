"""«Mi confermi il formato?»: la scheda in home sui formati stimati dal modello (S6-2).

Un prodotto col formato stimato resta fuori da `price_observation`, e il suo «conviene» non
arriva mai. La scheda chiede, tre alla volta, se la stima è giusta: «Sì» la conferma
(`conferma_formato`), «No» apre il dialogo per correggerla (`correggi_formato`, poi il magazzino
si ricalcola perché cambia la quantità comprata), «Non lo so» passa oltre per questa visita.

Lettura e scritture sono iniettate (`FormatiHome`), come le altre della home: i test senza
database ne passano di finte.

Selettori: `conferma-formati`, `domanda-formato`, `formato-si-<id>`, `formato-no-<id>`,
`formato-salta-<id>`; nel dialogo `dialogo-formato-<id>`, `formato-quantita`, `formato-unita`,
`formato-a-peso`, `formato-errore`, `formato-apri-revisione`, `formato-salva`, `formato-annulla`.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from nicegui import ui
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import (
    UNITA_FORMATO,
    CampoNonValido,
    FormatoDaConfermare,
    conferma_formato,
    correggi_formato,
    formati_da_confermare,
)
from sqlalchemy.exc import SQLAlchemyError

from spesometro_web.orologio import Orologio
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.stile.componenti import bottone_primario, link_azione, titolo_sezione

log = logging.getLogger(__name__)

DOMANDE_ALLA_VOLTA = 3
TESTO_TITOLO = "Mi confermi il formato?"
TESTO_PERCHE = "Mi serve per dirti se un'offerta conviene."
MESSAGGIO_NON_SALVATO = "Non riesco a salvare adesso. Riprova tra poco."


@dataclass(frozen=True, slots=True)
class FormatoCorretto:
    """Quello che la persona ha scritto nel dialogo; un campo svuotato è `''`."""

    a_peso: bool
    quantita: str
    unita: str


@dataclass(frozen=True, slots=True)
class FormatiHome:
    """La lettura della scheda e le sue due scritture, sui dati dell'utente dato."""

    leggi: Callable[[uuid.UUID], Awaitable[Sequence[FormatoDaConfermare]]]
    conferma: Callable[[uuid.UUID, uuid.UUID], Awaitable[None]]
    # Il messaggio per la persona, se ciò che ha scritto non va.
    correggi: Callable[[uuid.UUID, uuid.UUID, FormatoCorretto], Awaitable[str | None]]


def formati_home(session_factory: FabbricaSessioni, orologio: Orologio) -> FormatiHome:
    async def leggi(user_id: uuid.UUID) -> Sequence[FormatoDaConfermare]:
        async with session_factory() as session:
            return await formati_da_confermare(
                session, user_id=user_id, oggi=oggi_in_italia(orologio())
            )

    async def conferma(user_id: uuid.UUID, product_id: uuid.UUID) -> None:
        # `False` (già confermato o sparito): la domanda non serve più, esce lo stesso.
        async with session_factory() as session, session.begin():
            await conferma_formato(session, user_id=user_id, product_id=product_id)

    async def correggi(
        user_id: uuid.UUID, product_id: uuid.UUID, formato: FormatoCorretto
    ) -> str | None:
        async with session_factory() as session, session.begin():
            esito = await correggi_formato(
                session,
                user_id=user_id,
                product_id=product_id,
                a_peso=formato.a_peso,
                quantita=formato.quantita,
                unita=formato.unita,
            )
        if isinstance(esito, CampoNonValido):
            return esito.messaggio
        if esito:
            await ricalcola_magazzino_dopo(session_factory, user_id, oggi_in_italia(orologio()))
        return None

    return FormatiHome(leggi, conferma, correggi)


def testo_quantita(quantita: Decimal) -> str:
    """Senza zeri inutili e con la virgola: 1.500 → 1,5."""
    return format(quantita.normalize(), "f").replace(".", ",")


def testo_domanda(formato: FormatoDaConfermare) -> str:
    """«Latte UHT Parmalat: una confezione è 1 l?», «Banane: si pagano a peso, al kg?»."""
    nome = formato.nome
    if formato.marca and formato.marca.casefold() not in nome.casefold():
        nome = f"{nome} {formato.marca}"
    if formato.a_peso or formato.quantita is None:
        return f"{nome}: si pagano a peso, al kg?"
    return f"{nome}: una confezione è {testo_quantita(formato.quantita)} {formato.unita}?"


def mostra_conferma_formati(
    user_id: uuid.UUID,
    formati: Sequence[FormatoDaConfermare],
    azioni: FormatiHome,
    *,
    percorso_revisione: str,
) -> None:
    """La carta nel contenitore corrente; niente se non c'è niente da chiedere."""
    if not formati:
        return
    in_attesa = list(formati)
    mostrate: dict[uuid.UUID, ui.element] = {}

    def aggiungi() -> None:
        while in_attesa and len(mostrate) < DOMANDE_ALLA_VOLTA:
            formato = in_attesa.pop(0)
            with domande:
                mostrate[formato.product_id] = _domanda(
                    user_id, formato, azioni, risposto, percorso_revisione
                )

    def risposto(formato: FormatoDaConfermare) -> None:
        # Esce solo la domanda risposta: il dialogo aperto su un'altra resta com'è.
        voce = mostrate.pop(formato.product_id, None)
        if voce is None:
            return
        voce.delete()
        aggiungi()
        if not mostrate:
            carta.delete()

    carta = ui.column().classes("sc-carta w-full gap-3 q-pa-md").mark("conferma-formati")
    with carta:
        titolo_sezione(TESTO_TITOLO)
        ui.label(TESTO_PERCHE).classes("text-sm sc-secondario")
        domande = ui.column().classes("w-full gap-3")
        aggiungi()


def _domanda(
    user_id: uuid.UUID,
    formato: FormatoDaConfermare,
    azioni: FormatiHome,
    risposto: Callable[[FormatoDaConfermare], None],
    percorso_revisione: str,
) -> ui.element:
    id_ = formato.product_id

    async def si() -> None:
        try:
            await azioni.conferma(user_id, id_)
        except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
            log.warning("Formato non confermato: %s", type(errore).__name__)
            ui.notify(MESSAGGIO_NON_SALVATO, type="negative")
            return
        risposto(formato)

    with ui.column().classes("w-full gap-1") as voce:
        dialogo = _dialogo(user_id, formato, azioni, lambda: risposto(formato), percorso_revisione)
        ui.label(testo_domanda(formato)).mark("domanda-formato")
        with ui.row().classes("items-center gap-4"):
            bottone_primario("Sì", si).mark(f"formato-si-{id_}")
            link_azione("No", dialogo.open).mark(f"formato-no-{id_}")
            link_azione("Non lo so", lambda: risposto(formato)).mark(f"formato-salta-{id_}")
    return voce


def _dialogo(
    user_id: uuid.UUID,
    formato: FormatoDaConfermare,
    azioni: FormatiHome,
    salvato: Callable[[], None],
    percorso_revisione: str,
) -> ui.dialog:
    """«Quanto è una confezione?». Chiuso toccando fuori vale come «Annulla»: niente scritto."""

    def blocca(messaggio: str, *, revisione: bool) -> None:
        errore.set_text(messaggio)
        errore.set_visibility(True)
        apri_revisione.set_visibility(revisione)

    async def salva() -> None:
        corretto = FormatoCorretto(a_peso.value, quantita.value, unita.value or "")
        try:
            messaggio = await azioni.correggi(user_id, formato.product_id, corretto)
        except (SQLAlchemyError, OSError) as guasto:  # `CancelledError` passa
            log.warning("Formato non corretto: %s", type(guasto).__name__)
            blocca(MESSAGGIO_NON_SALVATO, revisione=False)
            return
        if messaggio is not None:
            blocca(messaggio, revisione=True)
            return
        dialogo.close()
        salvato()

    with ui.dialog().mark(f"dialogo-formato-{formato.product_id}") as dialogo, ui.card():
        titolo_sezione("Quanto è una confezione?")
        a_peso = ui.checkbox("Si paga a peso", value=False).mark("formato-a-peso")
        with ui.row().bind_visibility_from(a_peso, "value", backward=lambda v: not v):
            quantita = ui.input("Quantità").props("inputmode=decimal").mark("formato-quantita")
            unita = (
                ui.select(
                    list(UNITA_FORMATO),
                    label="Unità",
                    value=formato.unita if formato.unita in UNITA_FORMATO else None,
                )
                .classes("w-28")
                .mark("formato-unita")
            )
        errore = ui.label().classes("text-negative").props('role="alert"').mark("formato-errore")
        errore.set_visibility(False)
        apri_revisione = ui.link("Apri la revisione", percorso_revisione)
        apri_revisione.mark("formato-apri-revisione").set_visibility(False)
        with ui.row().classes("items-center gap-4"):
            bottone_primario("Salva", salva).mark("formato-salva")
            link_azione("Annulla", dialogo.close).mark("formato-annulla")
    return dialogo
