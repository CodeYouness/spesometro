"""Pagina della coda di revisione: ciò che il matching ha deciso da solo, dai casi meno sicuri.

La coda non blocca (ADR 0021): i dati `auto` sono già usati e qui si rivedono. Ogni elemento
(`spesometro_db.revisione`) ha il badge «non rivisto»; il formato stimato dal modello è in
evidenza e gli attributi non verificati sono «da verificare». Letture e scritture con l'utente
della sessione, mai dall'URL.

Sotto la coda, la sezione «Attributi da verificare» elenca i prodotti già confermati con gli
attributi non verificati: la conferma non vale per gli attributi (ADR 0021 punto 10), quindi la
pagina continua a segnarli; non sono elementi in revisione e la home non li conta.

Le azioni stanno in `_azioni_abbinamento` (conferma, cambia prodotto, rifiuta),
`_azioni_prodotto` (conferma, cambia gruppo, correggi) e `_azioni_da_verificare` (correggi, con
la spunta «attributi verificati»), con `ContestoRevisione` per scrivere e ridisegnare l'elenco.
I dialoghi delle azioni stanno in `dialoghi.py`, con i loro selettori.

Logica pura, testata in CI: `testo_formato` e `formato_in_evidenza` (il formato proposto dal
modello si vede subito), `testo_attributi` e `da_verificare`.

Selettori per i test: `elenco-revisione` (contenitore, figli in ordine), `elemento-revisione` e
`elemento-<id>` (un elemento: id dell'alias o del prodotto), `conferma` e `conferma-<id>`,
`non-rivisto` (badge), `formato-stimato`, `da-verificare-<id>`, `revisione-vuota`,
`attributi-da-verificare` (sezione), `prodotto-da-verificare` e `prodotto-da-verificare-<id>`,
`rifiuta` e `rifiuta-<id>`; quelli dei dialoghi in `dialoghi.py`.
"""

from decimal import Decimal

from nicegui import ui
from spesometro_core import Catena, UnitaDiVendita
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    ElementoInRevisione,
    ProdottoInRevisione,
    conferma_abbinamento,
    conferma_prodotto,
    elementi_in_revisione,
    prodotti_da_verificare,
    rifiuta_abbinamento,
)
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.revisione.dialoghi import (
    ContestoRevisione,
    pulsante_cambia_gruppo,
    pulsante_cambia_prodotto,
    pulsante_correggi,
)
from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA
from spesometro_web.sessione import utente_corrente_id

PERCORSO_REVISIONE = "/revisione"
MESSAGGIO_VUOTA = "Niente da rivedere: tutto ciò che il matching ha deciso è stato rivisto."


def _numero(valore: Decimal) -> str:
    """Senza zeri superflui né esponente, con la virgola: 1.500 → 1,5; 500 → 500."""
    return format(valore.normalize(), "f").replace(".", ",")


def testo_formato(prodotto: ProdottoInRevisione) -> str:
    """Il formato come stampato (o proposto dal modello, e allora «stimato»)."""
    if prodotto.unita_di_vendita == UnitaDiVendita.PESO_VARIABILE.value:
        return f"A peso ({prodotto.unita_base})"
    quantita, unita = prodotto.dimensione_originale_quantita, prodotto.dimensione_originale_unita
    if quantita is None or unita is None:
        return "Formato: mancante"
    etichetta = "Formato stimato" if prodotto.dimensione_stimata else "Formato"
    return f"{etichetta}: {_numero(quantita)} {unita}"


def formato_in_evidenza(prodotto: ProdottoInRevisione) -> bool:
    """Il formato non viene dalla riga ma dal modello: va guardato prima di confermare."""
    return prodotto.dimensione_stimata


def testo_attributi(prodotto: ProdottoInRevisione) -> str:
    return f"Attributi: {', '.join(prodotto.attributi) or 'nessuno'}"


def da_verificare(prodotto: ProdottoInRevisione) -> bool:
    """Gli attributi non sono verificati da una persona (anche se vuoti: le allergie restano
    fail-closed); la conferma non li verifica, solo la spunta della correzione."""
    return not prodotto.attributi_verificati


def _testo_confidenza(confidenza: Decimal | None) -> str:
    return (
        "Confidenza: non indicata" if confidenza is None else f"Confidenza: {_numero(confidenza)}"
    )


async def _conferma(elemento: ElementoInRevisione, contesto: ContestoRevisione) -> None:
    """Conferma l'elemento e ridisegna l'elenco. Se nel frattempo non era più `auto` (o non è
    dell'utente) non si scrive nulla: l'elenco riletto lo mostra com'è."""
    async with contesto.session_factory() as session, session.begin():
        if isinstance(elemento, AbbinamentoInRevisione):
            await conferma_abbinamento(session, user_id=contesto.user_id, alias_id=elemento.id)
        else:
            await conferma_prodotto(session, user_id=contesto.user_id, product_id=elemento.id)
    await contesto.aggiorna()


def _pulsante_conferma(elemento: ElementoInRevisione, contesto: ContestoRevisione) -> None:
    async def conferma() -> None:
        await _conferma(elemento, contesto)

    ui.button("Conferma", on_click=conferma).mark(f"conferma conferma-{elemento.id}")


def _pulsante_rifiuta(elemento: AbbinamentoInRevisione, contesto: ContestoRevisione) -> None:
    """Rifiuta l'abbinamento senza indicare quello giusto: le righe tornano da abbinare (la home
    offre «riprova») e quel prodotto non viene più proposto per quel testo in quella catena."""

    async def rifiuta() -> None:
        async with contesto.session_factory() as session, session.begin():
            await rifiuta_abbinamento(session, user_id=contesto.user_id, alias_id=elemento.id)
        await contesto.aggiorna()

    ui.button("Rifiuta", on_click=rifiuta).props("flat color=negative").mark(
        f"rifiuta rifiuta-{elemento.id}"
    )


def _azioni_abbinamento(elemento: AbbinamentoInRevisione, contesto: ContestoRevisione) -> None:
    """I pulsanti di un abbinamento: conferma, cambia prodotto e rifiuta."""
    with ui.row():
        _pulsante_conferma(elemento, contesto)
        pulsante_cambia_prodotto(elemento, contesto)
        _pulsante_rifiuta(elemento, contesto)


def _azioni_prodotto(elemento: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """I pulsanti di un prodotto: conferma, cambia gruppo e correggi. Conferma vale per
    abbinamento, gruppo e formato, non per gli attributi: li verifica solo la correzione."""
    with ui.row():
        _pulsante_conferma(elemento, contesto)
        pulsante_cambia_gruppo(elemento, contesto)
        pulsante_correggi(elemento, contesto)


def _azioni_da_verificare(prodotto: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """I pulsanti di un prodotto confermato con attributi da verificare: la correzione, con la
    spunta «attributi verificati»."""
    with ui.row():
        pulsante_correggi(prodotto, contesto)


def _mostra_abbinamento(elemento: AbbinamentoInRevisione, contesto: ContestoRevisione) -> None:
    catena = NOMI_CATENA.get(Catena(elemento.catena), elemento.catena)
    with ui.row().classes("items-center"):
        badge_non_rivisto()
        ui.label("Abbinamento").classes("text-bold")
    ui.label(f"«{elemento.testo_grezzo}» ({catena}) → {elemento.nome_prodotto}")
    ui.label(_testo_confidenza(elemento.confidenza)).classes("text-caption")
    _azioni_abbinamento(elemento, contesto)


def _mostra_prodotto(prodotto: ProdottoInRevisione) -> None:
    """Il prodotto, in coda (`auto`, col badge «non rivisto») o tra i «da verificare»."""
    with ui.row().classes("items-center"):
        badge_non_rivisto(prodotto.stato)
        ui.label("Prodotto").classes("text-bold")
    marca = f" ({prodotto.marca})" if prodotto.marca else ""
    ui.label(f"{prodotto.nome}{marca}")
    ui.label(f"Gruppo: {prodotto.nome_gruppo or 'nessuno'}")
    formato = ui.label(testo_formato(prodotto))
    if formato_in_evidenza(prodotto):
        formato.classes("text-warning text-bold").mark("formato-stimato")
    _mostra_attributi(prodotto)


def _mostra_attributi(prodotto: ProdottoInRevisione) -> None:
    with ui.row().classes("items-center"):
        ui.label(testo_attributi(prodotto))
        if da_verificare(prodotto):
            ui.badge("da verificare", color="negative").props("outline").mark(
                f"da-verificare-{prodotto.id}"
            )


def _mostra_elemento(elemento: ElementoInRevisione, contesto: ContestoRevisione) -> None:
    with ui.card().mark(f"elemento-revisione elemento-{elemento.id}"):
        if isinstance(elemento, AbbinamentoInRevisione):
            _mostra_abbinamento(elemento, contesto)
        else:
            _mostra_prodotto(elemento)
            ui.label(_testo_confidenza(elemento.confidenza)).classes("text-caption")
            _azioni_prodotto(elemento, contesto)


def _mostra_da_verificare(prodotto: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """Un prodotto già confermato con gli attributi non verificati (fuori dalla coda)."""
    with ui.card().mark(f"prodotto-da-verificare prodotto-da-verificare-{prodotto.id}"):
        _mostra_prodotto(prodotto)
        _azioni_da_verificare(prodotto, contesto)


def registra(*, session_factory: FabbricaSessioni) -> None:
    @ui.page(PERCORSO_REVISIONE)
    async def pagina_revisione() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")

        @ui.refreshable
        async def elenco() -> None:
            async with session_factory() as session:
                elementi = await elementi_in_revisione(session, user_id=user_id)
                da_verificare = await prodotti_da_verificare(session, user_id=user_id)
            if elementi:
                with ui.column().mark("elenco-revisione"):
                    for elemento in elementi:
                        _mostra_elemento(elemento, contesto)
            else:
                ui.label(MESSAGGIO_VUOTA).mark("revisione-vuota")
            if da_verificare:
                with ui.column().mark("attributi-da-verificare"):
                    ui.label("Attributi da verificare").classes("text-lg")
                    ui.label(
                        "Prodotti confermati: la conferma non vale per gli attributi, "
                        "che restano da verificare."
                    )
                    for prodotto in da_verificare:
                        _mostra_da_verificare(prodotto, contesto)

        async def aggiorna() -> None:
            await elenco.refresh()

        contesto = ContestoRevisione(
            session_factory=session_factory, user_id=user_id, aggiorna=aggiorna
        )
        ui.label("Coda di revisione").classes("text-2xl")
        ui.label(
            "Ciò che il matching ha deciso da solo, dai casi meno sicuri. "
            "I dati sono già usati: qui li confermi."
        )
        ui.link("Home", "/").mark("link-home")
        await elenco()
        return None
