"""Pagina della coda di revisione: ciò che il matching ha deciso da solo, dai casi meno sicuri.

La coda non blocca (ADR 0021): i dati `auto` sono già usati e qui si rivedono. Ogni elemento
(`spesometro_db.revisione`) ha il badge «non rivisto»; il formato stimato dal modello è in
evidenza e gli attributi non verificati sono «da verificare». Letture e scritture con l'utente
della sessione, mai dall'URL.

Sotto la coda, la sezione «Da completare» elenca i prodotti già rivisti con gli attributi non
verificati o il formato ancora stimato: la conferma non vale per gli attributi (ADR 0021 punto
10) e lo spostamento in un altro gruppo non vale per il formato, quindi la pagina continua a
segnarli; non sono elementi in revisione e la home non li conta.

In fondo, la sezione «Righe messe da parte» elenca le righe che la regola ha riconosciuto come
«non prodotto» (sacchetti, cauzioni, vuoti), con «È un prodotto»: la riga torna da abbinare e
il matching del suo scontrino si accoda (`messe_da_parte.rimetti_da_abbinare`). Non sono
elementi in revisione né righe da abbinare: nessun contatore della home le conta finché
l'utente non le rimette. Un errore del database al clic si dice all'utente.

Le azioni stanno in `_azioni_abbinamento` (conferma, cambia prodotto, rifiuta),
`_azioni_prodotto` (conferma, cambia gruppo, correggi) e `_azioni_da_completare` (correggi, con
la spunta «attributi verificati», e conferma del formato stimato), con `ContestoRevisione` per
scrivere e ridisegnare l'elenco.
I dialoghi delle azioni stanno in `dialoghi.py`, con i loro selettori.

Il magazzino si ricalcola (`ContestoRevisione.dopo_la_scrittura`, ADR 0022 punto 6) dopo il
commit di ogni azione riuscita che può cambiare prodotto, gruppo o formato delle righe: cambia
prodotto, cambia gruppo, sposta in gruppo nuovo, correggi (anche dai «Da completare»), rifiuta.
Non dopo «Conferma» e «Conferma formato», che non cambiano gli acquisti, né dopo «È un
prodotto», che accoda un matching: ricalcola quello, alla fine.

Logica pura, testata in CI: `testo_formato` e `formato_in_evidenza` (il formato proposto dal
modello si vede subito), `testo_attributi`, `da_verificare` e `testo_riga_messa_da_parte`.

Selettori per i test: `elenco-revisione` (contenitore, figli in ordine), `elemento-revisione` e
`elemento-<id>` (un elemento: id dell'alias o del prodotto), `conferma` e `conferma-<id>`,
`non-rivisto` (badge), `formato-stimato`, `da-verificare-<id>`, `revisione-vuota`,
`da-completare` (sezione), `prodotto-da-completare` e `prodotto-da-completare-<id>`,
`conferma-formato-<id>`, `rifiuta` e `rifiuta-<id>`, `messe-da-parte` (sezione),
`riga-messa-da-parte-<id>` e `e-un-prodotto-<id>` (id della `ReceiptLine`); quelli dei dialoghi
in `dialoghi.py`.
"""

import logging
from decimal import Decimal

from nicegui import ui
from spesometro_core import Catena, UnitaDiVendita
from spesometro_core.guardrail import Rifiutato, messaggio_rifiuto
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    ElementoInRevisione,
    ProdottoInRevisione,
    RigaMessaDaParte,
    conferma_abbinamento,
    conferma_formato,
    conferma_prodotto,
    elementi_in_revisione,
    prodotti_da_completare,
    rifiuta_abbinamento,
    righe_messe_da_parte,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from spesometro_web.badge import badge_non_rivisto
from spesometro_web.cornice import cornice
from spesometro_web.orologio import Orologio
from spesometro_web.revisione.dialoghi import (
    ContestoRevisione,
    pulsante_cambia_gruppo,
    pulsante_cambia_prodotto,
    pulsante_correggi,
)
from spesometro_web.revisione.messe_da_parte import EsitoRimessa, rimetti_da_abbinare
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.salvataggio.vista_bozza import NOMI_CATENA
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import macchina
from spesometro_web.stile.componenti import titolo as titolo_pagina

log = logging.getLogger(__name__)

PERCORSO_REVISIONE = "/revisione"
MESSAGGIO_VUOTA = "Niente da rivedere: tutto ciò che il matching ha deciso è stato rivisto."
MESSAGGIO_RIMESSA = "Riga rimessa tra quelle da abbinare"
MESSAGGIO_ERRORE_RIMESSA = "Non è stato possibile rimettere la riga: riprova tra poco."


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


def testo_riga_messa_da_parte(riga: RigaMessaDaParte) -> str:
    """Il testo come stampato, catena, data e ora dello scontrino, quantità e prezzo della riga."""
    catena = NOMI_CATENA.get(Catena(riga.catena), riga.catena)
    quando = riga.data_ora.strftime("%d/%m/%Y %H:%M")
    prezzo = f"{riga.prezzo:.2f}".replace(".", ",")
    return (
        f"«{riga.testo_grezzo}» · {catena}, {quando} · quantità {_numero(riga.quantita)} · "
        f"{prezzo} €"
    )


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
            rifiutato = await rifiuta_abbinamento(
                session, user_id=contesto.user_id, alias_id=elemento.id
            )
        await contesto.dopo_la_scrittura(cambia_gli_acquisti=rifiutato)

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


def _azioni_da_completare(prodotto: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """I pulsanti di un prodotto rivisto da completare: la correzione, con la spunta «attributi
    verificati», e, se il formato è stimato, la sua conferma."""

    async def conferma() -> None:
        async with contesto.session_factory() as session, session.begin():
            await conferma_formato(session, user_id=contesto.user_id, product_id=prodotto.id)
        await contesto.aggiorna()

    with ui.row():
        if prodotto.dimensione_stimata:
            ui.button("Conferma formato", on_click=conferma).mark(f"conferma-formato-{prodotto.id}")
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
            macchina("da verificare").classes("sc-avviso").mark(f"da-verificare-{prodotto.id}")


def _mostra_elemento(elemento: ElementoInRevisione, contesto: ContestoRevisione) -> None:
    with ui.card().mark(f"elemento-revisione elemento-{elemento.id}"):
        if isinstance(elemento, AbbinamentoInRevisione):
            _mostra_abbinamento(elemento, contesto)
        else:
            _mostra_prodotto(elemento)
            ui.label(_testo_confidenza(elemento.confidenza)).classes("text-caption")
            _azioni_prodotto(elemento, contesto)


def _mostra_da_completare(prodotto: ProdottoInRevisione, contesto: ContestoRevisione) -> None:
    """Un prodotto già rivisto con attributi non verificati o formato stimato (fuori dalla
    coda)."""
    with ui.card().mark(f"prodotto-da-completare prodotto-da-completare-{prodotto.id}"):
        _mostra_prodotto(prodotto)
        _azioni_da_completare(prodotto, contesto)


def _mostra_messa_da_parte(riga: RigaMessaDaParte, contesto: ContestoRevisione) -> None:
    """Una riga messa da parte, con «È un prodotto». Se nel frattempo non era più messa da parte
    (o non è dell'utente) non si scrive nulla: l'elenco riletto lo mostra com'è."""

    async def e_un_prodotto() -> None:
        try:
            esito = await rimetti_da_abbinare(
                contesto.session_factory,
                user_id=contesto.user_id,
                receipt_line_id=riga.id,
                adesso=contesto.orologio(),
            )
        except (SQLAlchemyError, OSError) as errore:  # non `Exception`: `CancelledError` passa
            log.warning("«È un prodotto» non riuscito: %s", type(errore).__name__)
            ui.notify(MESSAGGIO_ERRORE_RIMESSA, type="negative")
            return
        if isinstance(esito, Rifiutato):
            ui.notify(messaggio_rifiuto(esito))
            return
        if esito is EsitoRimessa.RIMESSA:
            ui.notify(MESSAGGIO_RIMESSA)
        await contesto.aggiorna()

    with ui.row().classes("items-center").mark(f"riga-messa-da-parte-{riga.id}"):
        ui.label(testo_riga_messa_da_parte(riga))
        ui.button("È un prodotto", on_click=e_un_prodotto).props("flat").mark(
            f"e-un-prodotto-{riga.id}"
        )


def registra(*, session_factory: FabbricaSessioni, orologio: Orologio) -> None:
    @ui.page(PERCORSO_REVISIONE)
    async def pagina_revisione() -> RedirectResponse | None:
        # Dalla sessione, mai dall'URL; senza sessione il middleware ha già mandato al login.
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)

        @ui.refreshable
        async def elenco() -> None:
            async with session_factory() as session:
                elementi = await elementi_in_revisione(session, user_id=user_id)
                da_completare = await prodotti_da_completare(session, user_id=user_id)
                messe_da_parte = await righe_messe_da_parte(session, user_id=user_id)
            if elementi:
                with ui.column().mark("elenco-revisione"):
                    for elemento in elementi:
                        _mostra_elemento(elemento, contesto)
            else:
                ui.label(MESSAGGIO_VUOTA).mark("revisione-vuota")
            if da_completare:
                with ui.column().mark("da-completare"):
                    ui.label("Da completare").classes("text-lg")
                    ui.label(
                        "Prodotti rivisti: la conferma non vale per gli attributi, che restano "
                        "da verificare; un formato stimato resta da confermare o correggere."
                    )
                    for prodotto in da_completare:
                        _mostra_da_completare(prodotto, contesto)
            if messe_da_parte:
                with ui.column().mark("messe-da-parte"):
                    ui.label("Righe messe da parte").classes("text-lg")
                    ui.label(
                        "Righe che il matching ha riconosciuto come non prodotto (sacchetti, "
                        "cauzioni, vuoti) e non abbina. Se una è un prodotto, rimettila tra "
                        "quelle da abbinare."
                    )
                    for riga in messe_da_parte:
                        _mostra_messa_da_parte(riga, contesto)

        async def aggiorna() -> None:
            await elenco.refresh()

        async def ricalcola() -> bool:
            # Il giorno al momento dell'azione, non all'apertura della pagina.
            return await ricalcola_magazzino_dopo(
                session_factory, user_id, oggi_in_italia(orologio())
            )

        contesto = ContestoRevisione(
            session_factory=session_factory,
            user_id=user_id,
            aggiorna=aggiorna,
            ricalcola=ricalcola,
            orologio=orologio,
        )
        titolo_pagina("Coda di revisione")
        ui.label(
            "Ciò che il matching ha deciso da solo, dai casi meno sicuri. "
            "I dati sono già usati: qui li confermi."
        )
        await elenco()
        return None
