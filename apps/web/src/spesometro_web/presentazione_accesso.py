"""La parte di presentazione della pagina `/login` (DESIGN.md, «Accesso»): cosa fa l'app, un
cartellino d'esempio con la legenda dei colori, la nota sull'account demo. Solo testi fissi:
nessun dato, la pagina è pubblica."""

from nicegui import ui

from spesometro_web.stile.componenti import etichetta

TESTO_FRASE = "Ti dice se un'offerta conviene a te, non al volantino."
TESTO_SPIEGAZIONE = (
    "Legge i tuoi scontrini e i volantini di Lidl, Eurospin e Coop, stima cosa sta finendo in "
    "casa e prepara la lista. Decidi sempre tu."
)
TESTO_DEMO = (
    "Account demo con storico sintetico, nessun dato reale. Le credenziali sono nel documento "
    "di consegna."
)
TESTO_REGISTRAZIONE = "Registrazione chiusa: si entra solo su invito."
LEGENDA = (
    "Il confronto è con quello che paghi tu, dagli scontrini.",
    "Giallo = conviene.",
    "Tratteggio = lo ha deciso la macchina.",
    "Blu = l'hai confermato tu.",
)


def mostra_presentazione() -> None:
    """Logotipo, frase, spiegazione e cartellino d'esempio, nel contenitore corrente."""
    with ui.column().classes("sc-accesso-presentazione"):
        ui.label("SPESOMETRO").classes("sc-logotipo")
        frase = ui.label(TESTO_FRASE).classes("sc-accesso-frase")
        frase.tag = "h1"
        ui.label(TESTO_SPIEGAZIONE).classes("sc-secondario sc-accesso-spiegazione")
        with ui.row().classes("no-wrap items-start gap-4 sc-solo-desktop").mark("esempio"):
            _cartellino_d_esempio()
            with ui.column().classes("gap-1 sc-accesso-legenda"):
                for riga in LEGENDA:
                    etichetta(riga)


def _cartellino_d_esempio() -> None:
    """Un cartellino «conviene» con valori fissi d'esempio: mostra come si leggono le schermate.
    Nascosto ai lettori di schermo, che hanno già la legenda in parole."""
    with (
        ui.element("div")
        .classes("sc-cartellino sc-cartellino-conviene sc-accesso-cartellino")
        .props('aria-hidden="true"')
    ):
        with ui.row().classes("w-full justify-between no-wrap"):
            etichetta("Eurospin")
            etichetta("fino al 13/12")
        ui.label("Caffè macinato per moka 250 g").classes("text-base font-semibold leading-tight")
        with ui.row().classes("w-full justify-between items-end no-wrap"):
            ui.label("2,24 €").classes("sc-prezzo")
            ui.label("8,96 €/kg").classes("sc-mono")
        with (
            ui.element("div").classes("sc-cartellino-filetto"),
            ui.element("span").classes("sc-verdetto sc-verdetto-conviene"),
        ):
            ui.element("span").classes("sc-segno sc-segno-giu")
            ui.label("Conviene")
            ui.label("−25%")
        ui.label("Tu lo paghi di solito 12,02 € al kg").classes("text-sm")
