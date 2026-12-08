"""La bozza di uno scontrino: ciò che il modello ha letto, da correggere e confermare.

Catena, data, ora, totale, righe (testo, quantità, prezzo, sconto) e sconti di scontrino, dalla
`estrazione_grezza` del `risultato` (già redatta) passata per lo schema `Scontrino` del dominio.
Tutto si corregge nella pagina (ticket 12); righe e sconti di scontrino si aggiungono e si
tolgono. La bozza in modifica (`BozzaInModifica`) è lo stato della pagina: si salva solo il
risultato della conferma. Data o ora mancanti restano campi vuoti, mai dedotte. Il browser non
riceve mai un URL del bucket.

Logica pura, testata in CI senza database: `bozza_in_modifica` (dallo `Scontrino` estratto),
`leggi_bozza` (lo `Scontrino` corretto e lo stato `auto`/`rivisto` di ogni riga, o i campi da
correggere) e `discrepanza_della_bozza` (con `discrepanza_somma_totale`, a ogni modifica).

Punti di aggancio: `mostra_bozza` riceve un `ContestoBozza` con le dipendenze della pagina e
`aggiorna`, che rilegge il `Job` e ridisegna la pagina (per esempio dopo conferma o scarto).
Selettori per i test: `campo-catena|data|ora|totale`, `riga-<n>-testo|quantita|prezzo|sconto`,
`togli-riga-<n>`, `aggiungi-riga`, `sconto-<n>-descrizione|importo`, `togli-sconto-<n>`,
`aggiungi-sconto`, `conferma`, `conferma-bloccata`, `scarta`, `dialogo-scarto`,
`scarta-conferma`, `scarta-annulla` (`<n>` è la posizione, da 1).
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from nicegui import ui
from nicegui.elements.mixins.value_element import ValueElement
from nicegui.events import ValueChangeEventArguments
from pydantic import ValidationError
from spesometro_core import (
    Catena,
    RigaScontrino,
    ScontoScontrino,
    Scontrino,
    StatoProvenienza,
    discrepanza_somma_totale,
)
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.conferma import Bloccata, conferma_bozza, scarta_bozza
from spesometro_web.stile.componenti import titolo_sezione
from spesometro_web.storage import Storage

MANCANTE = "mancante"
AVVISO_CONFERMA_CON_DISCREPANZA = (
    "La somma non torna: confermando, lo scontrino si salva con la discrepanza."
)
AVVISO_SCARTO = (
    "Scartare la bozza? La foto viene eliminata e le correzioni si perdono; "
    "lo stesso file si potrà caricare di nuovo."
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


@dataclass
class RigaInModifica:
    """Una riga della bozza nella pagina: i campi come li scrive l'utente.

    `originale` è la riga estratta da cui nasce (`None` se aggiunta): l'identità della riga
    nello stato della pagina, così lo stato `auto`/`rivisto` non dipende dalla posizione.
    """

    testo: str = ""
    quantita: str = ""
    prezzo: str = ""
    sconto: str = ""
    originale: RigaScontrino | None = None


@dataclass
class ScontoInModifica:
    """Uno sconto di scontrino nella pagina."""

    descrizione: str = ""
    importo: str = ""


@dataclass
class BozzaInModifica:
    """La bozza in modifica: lo stato della pagina, mai salvato prima della conferma.

    Testi come nei campi della pagina: un campo vuoto (`''`, regola NiceGUI 4.0) è mancante.
    `catena` è il valore di `Catena`, `data` è `AAAA-MM-GG`, `ora` è `HH:MM`, gli importi con
    la virgola o il punto.
    """

    catena: str
    data: str
    ora: str
    totale: str
    righe: list[RigaInModifica] = field(default_factory=list)
    sconti: list[ScontoInModifica] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class BozzaValida:
    """La bozza passa per lo schema `Scontrino`: `stati` è la provenienza di ogni riga."""

    scontrino: Scontrino
    stati: list[StatoProvenienza]


@dataclass(frozen=True, slots=True)
class BozzaNonValida:
    """La bozza viola lo schema `Scontrino`: `campi` nomina i campi da correggere, in ordine."""

    campi: list[str]

    @property
    def messaggio(self) -> str:
        # Solo i nomi dei campi: nessun valore, né scritto né del limite.
        return f"Da correggere prima di confermare: {'; '.join(self.campi)}."


# I campi dello schema con un nome diverso nella pagina; gli altri si chiamano uguali.
NOMI_CAMPO = {"testo_grezzo": "testo", "quantita": "quantità"}


def bozza_in_modifica(scontrino: Scontrino) -> BozzaInModifica:
    """La bozza da correggere, dallo `Scontrino` estratto."""
    return BozzaInModifica(
        catena=scontrino.catena.value,
        data="" if scontrino.data is None else scontrino.data.isoformat(),
        ora="" if scontrino.ora is None else scontrino.ora.strftime("%H:%M"),
        totale=numero(scontrino.totale),
        righe=[
            RigaInModifica(
                testo=riga.testo_grezzo,
                quantita=numero(riga.quantita),
                prezzo=numero(riga.prezzo),
                sconto=numero(riga.sconto),
                originale=riga,
            )
            for riga in scontrino.righe
        ],
        sconti=[
            ScontoInModifica(descrizione=s.descrizione, importo=numero(s.importo))
            for s in scontrino.sconti_scontrino
        ],
    )


def leggi_bozza(bozza: BozzaInModifica) -> BozzaValida | BozzaNonValida:
    """La bozza in modifica passata per lo schema `Scontrino` del dominio.

    Gli stessi range-check dell'estrazione: una violazione nomina il campo («riga 3,
    quantità»). In più, solo qui, i decimali che il database salva (`DECIMALI`): un valore con
    più decimali verrebbe arrotondato in silenzio (o, per una quantità, portato a zero). Lo
    schema `Scontrino` di `core` non cambia: lo usa anche l'estrazione. Data e ora mancanti non
    sono violazioni dello schema: le blocca la conferma. Una riga è `rivisto` se diversa dalla
    riga estratta da cui nasce, o se aggiunta.
    """
    dati = _dati_della_bozza(bozza)
    violazioni = _troppi_decimali(dati)
    scontrino: Scontrino | None = None
    try:
        scontrino = Scontrino.model_validate(dati)
    except ValidationError as errore:
        violazioni += [tuple(e["loc"]) for e in errore.errors()]
    if violazioni or scontrino is None:
        campi = [_nome_campo(loc) for loc in sorted(violazioni, key=_ordine_campo)]
        return BozzaNonValida(list(dict.fromkeys(campi)))
    stati = [
        StatoProvenienza.AUTO if letta == riga.originale else StatoProvenienza.RIVISTO
        for letta, riga in zip(scontrino.righe, bozza.righe, strict=True)
    ]
    return BozzaValida(scontrino=scontrino, stati=stati)


def discrepanza_della_bozza(bozza: BozzaInModifica) -> Decimal | None:
    """La discrepanza della bozza in modifica, con `discrepanza_somma_totale` del dominio.

    Conta solo gli importi: una violazione altrove (quantità, data) non la nasconde. `None` se
    un importo manca o non è un numero; uno sconto di riga vuoto vale zero, come nello schema.
    """
    try:
        righe = [
            RigaScontrino.model_construct(
                prezzo=_decimale(riga.prezzo),
                sconto=_decimale(riga.sconto) if riga.sconto.strip() else Decimal(0),
            )
            for riga in bozza.righe
        ]
        sconti = [
            ScontoScontrino.model_construct(importo=_decimale(s.importo)) for s in bozza.sconti
        ]
        totale = _decimale(bozza.totale)
    except InvalidOperation:
        return None
    return discrepanza_somma_totale(
        Scontrino.model_construct(totale=totale, righe=righe, sconti_scontrino=sconti)
    )


def _decimale(valore: str) -> Decimal:
    numero = Decimal(valore.strip().replace(",", "."))
    if not numero.is_finite():
        raise InvalidOperation(valore)
    return numero


type Posizione = tuple[int | str, ...]

# I decimali che le colonne salvano (`models.py`): `receipt_line.quantita` Numeric(10,3);
# `receipt.totale`, `receipt_line.prezzo` e `sconto` Numeric(10,2). Gli sconti di scontrino
# stanno in JSONB, che non arrotonda: per loro vale la regola degli importi, al centesimo.
DECIMALI_QUANTITA = 3
DECIMALI_IMPORTO = 2
DECIMALI_RIGA = {
    "quantita": DECIMALI_QUANTITA,
    "prezzo": DECIMALI_IMPORTO,
    "sconto": DECIMALI_IMPORTO,
}


def _decimali(valore: str) -> int:
    """I decimali significativi (1,250 ne ha 2); 0 se il valore non è un numero (ci pensa lo
    schema)."""
    try:
        numero = Decimal(valore)
    except InvalidOperation:
        return 0
    if not numero.is_finite():
        return 0
    esponente = numero.normalize().as_tuple().exponent
    return max(0, -int(esponente))


def _troppi_decimali(dati: Mapping[str, Any]) -> list[Posizione]:
    """Le posizioni (come quelle di Pydantic) dei valori con più decimali di quanti ne salva il
    database."""
    violazioni: list[Posizione] = []
    if _decimali(dati.get("totale", "")) > DECIMALI_IMPORTO:
        violazioni.append(("totale",))
    for i, riga in enumerate(dati["righe"]):
        violazioni += [
            ("righe", i, nome)
            for nome, massimo in DECIMALI_RIGA.items()
            if _decimali(riga.get(nome, "")) > massimo
        ]
    for i, sconto in enumerate(dati["sconti_scontrino"]):
        if _decimali(sconto.get("importo", "")) > DECIMALI_IMPORTO:
            violazioni.append(("sconti_scontrino", i, "importo"))
    return violazioni


_CAMPI_SCONTRINO = list(Scontrino.model_fields)
_CAMPI_DI = {
    "righe": list(RigaScontrino.model_fields),
    "sconti_scontrino": list(ScontoScontrino.model_fields),
}


def _ordine_campo(loc: Posizione) -> tuple[int, int, int]:
    """L'ordine dei campi nello schema, lo stesso in cui Pydantic riporta le violazioni.

    Senza nome di campo (la regola dello sconto sul prezzo della riga) il campo è lo sconto.
    """
    match loc:
        case (str(nome), int(i), str(sotto), *_):
            return (_posizione(_CAMPI_SCONTRINO, nome), i, _posizione(_CAMPI_DI[nome], sotto))
        case ("righe", int(i)):
            return (_posizione(_CAMPI_SCONTRINO, "righe"), i, _CAMPI_DI["righe"].index("sconto"))
        case (str(nome), *_):
            return (_posizione(_CAMPI_SCONTRINO, nome), -1, -1)
    return (len(_CAMPI_SCONTRINO), -1, -1)


def _posizione(campi: list[str], nome: str) -> int:
    return campi.index(nome) if nome in campi else len(campi)


def _nome_campo(loc: Posizione) -> str:
    """Il campo nominato dalla posizione di Pydantic: («righe», 2, «quantita») → «riga 3, quantità».

    Senza nome di campo (la regola dello sconto sul prezzo della riga) il campo è lo sconto.
    """
    match loc:
        case ("righe", int(i), str(nome)):
            return f"riga {i + 1}, {NOMI_CAMPO.get(nome, nome)}"
        case ("righe", int(i)):
            return f"riga {i + 1}, sconto"
        case ("sconti_scontrino", int(i), str(nome)):
            return f"sconto di scontrino {i + 1}, {NOMI_CAMPO.get(nome, nome)}"
        case (str(nome), *_):
            return NOMI_CAMPO.get(nome, nome)
    return "bozza"


def _dati_della_bozza(bozza: BozzaInModifica) -> dict[str, Any]:
    """I dati per lo schema: un campo vuoto non c'è (mancante); importi con il punto."""

    def presenti(**campi: str) -> dict[str, str]:
        return {nome: valore for nome, valore in campi.items() if valore.strip()}

    def importo(valore: str) -> str:
        return valore.strip().replace(",", ".")

    return {
        **presenti(catena=bozza.catena, data=bozza.data, ora=bozza.ora),
        **presenti(totale=importo(bozza.totale)),
        "righe": [
            presenti(
                testo_grezzo=riga.testo,
                quantita=importo(riga.quantita),
                prezzo=importo(riga.prezzo),
                sconto=importo(riga.sconto),
            )
            for riga in bozza.righe
        ],
        "sconti_scontrino": [
            presenti(descrizione=s.descrizione, importo=importo(s.importo)) for s in bozza.sconti
        ],
    }


def euro(importo: Decimal) -> str:
    return f"{importo:.2f}".replace(".", ",") + " €"


def numero(valore: Decimal) -> str:
    return str(valore).replace(".", ",")


def testo_data(valore: date | None) -> str:
    return MANCANTE if valore is None else valore.strftime("%d/%m/%Y")


def testo_discrepanza(discrepanza: Decimal) -> str | None:
    """L'avviso se la somma non torna, con l'importo e il segno; `None` se torna al centesimo."""
    if discrepanza == 0:
        return None
    segno = "+" if discrepanza > 0 else "-"
    return (
        f"Discrepanza di {segno}{euro(abs(discrepanza))}: "
        "la somma delle righe non torna con il totale."
    )


def testo_data_scritta(valore: str) -> str:
    """La data scritta nel campo (`AAAA-MM-GG`) come la legge l'utente; vuota → mancante."""
    if not valore.strip():
        return MANCANTE
    try:
        return testo_data(date.fromisoformat(valore.strip()))
    except ValueError:
        return valore


def testo_importo_scritto(valore: str) -> str:
    """L'importo scritto nel campo in euro; vuoto → mancante; illeggibile → com'è scritto."""
    if not valore.strip():
        return MANCANTE
    try:
        return euro(_decimale(valore))
    except InvalidOperation:
        return valore


def riepilogo_riga(riga: RigaInModifica) -> str:
    """Una riga della bozza in modifica come si salverà: uno sconto vuoto vale zero."""
    sconto = riga.sconto if riga.sconto.strip() else "0"
    return (
        f"{riga.testo or MANCANTE}: quantità {riga.quantita or MANCANTE} · "
        f"prezzo {testo_importo_scritto(riga.prezzo)} · "
        f"sconto {testo_importo_scritto(sconto)}"
    )


RIGA_CAMPI = (
    ("testo", "Testo"),
    ("quantita", "Quantità"),
    ("prezzo", "Prezzo"),
    ("sconto", "Sconto"),
)
SCONTO_CAMPI = (("descrizione", "Descrizione"), ("importo", "Importo"))


def mostra_bozza(risultato: Mapping[str, Any], contesto: ContestoBozza) -> None:
    """Disegna la bozza da correggere nel contenitore corrente.

    La bozza in modifica è lo stato di questa pagina: né il `Job` né il database cambiano
    prima della conferma. Ogni modifica ridisegna il riepilogo e la discrepanza; aggiungere o
    togliere una riga o uno sconto ridisegna anche l'elenco. `contesto` è per le azioni.
    """
    bozza = bozza_in_modifica(scontrino_della_bozza(risultato))

    def cambiato() -> None:
        bloccata.visible = False
        riepilogo.refresh()

    def elenco_cambiato() -> None:
        righe.refresh()
        sconti.refresh()
        cambiato()

    def collega(elemento: ValueElement[Any], oggetto: object, nome: str, marker: str) -> None:
        """Il campo scrive nella bozza in modifica; un campo svuotato vale `''` (NiceGUI 4.0)."""

        def scrivi(evento: ValueChangeEventArguments[Any]) -> None:
            setattr(oggetto, nome, evento.value or "")
            cambiato()

        elemento.on_value_change(scrivi).mark(marker)

    @ui.refreshable
    def righe() -> None:
        for n, riga in enumerate(bozza.righe, start=1):
            with ui.row().classes("items-center").mark(f"bozza-riga riga-{n}"):
                for nome, etichetta in RIGA_CAMPI:
                    collega(
                        ui.input(etichetta, value=getattr(riga, nome)).props("dense"),
                        riga,
                        nome,
                        f"riga-{n}-{nome}",
                    )
                ui.button("Togli", on_click=lambda r=riga: togli(bozza.righe, r)).props(
                    "flat dense"
                ).mark(f"togli-riga-{n}")

    @ui.refreshable
    def sconti() -> None:
        for n, sconto in enumerate(bozza.sconti, start=1):
            with ui.row().classes("items-center").mark(f"bozza-sconto sconto-{n}"):
                for nome, etichetta in SCONTO_CAMPI:
                    collega(
                        ui.input(etichetta, value=getattr(sconto, nome)).props("dense"),
                        sconto,
                        nome,
                        f"sconto-{n}-{nome}",
                    )
                ui.button("Togli", on_click=lambda s=sconto: togli(bozza.sconti, s)).props(
                    "flat dense"
                ).mark(f"togli-sconto-{n}")

    def togli(elenco: list[Any], elemento: object) -> None:
        # Per identità: due righe uguali restano distinte.
        elenco[:] = [e for e in elenco if e is not elemento]
        elenco_cambiato()

    def aggiungi(elenco: list[Any], nuovo: object) -> None:
        elenco.append(nuovo)
        elenco_cambiato()

    @ui.refreshable
    def riepilogo() -> None:
        ui.label("Riepilogo").classes("text-lg")
        ui.label(f"Catena: {NOMI_CATENA[Catena(bozza.catena)]}").mark("bozza-catena")
        ui.label(f"Data: {testo_data_scritta(bozza.data)}").mark("bozza-data")
        ui.label(f"Ora: {bozza.ora.strip() or MANCANTE}").mark("bozza-ora")
        ui.label(f"Totale: {testo_importo_scritto(bozza.totale)}").mark("bozza-totale")
        for riga in bozza.righe:
            ui.label(riepilogo_riga(riga)).mark("riepilogo-riga")
        for sconto in bozza.sconti:
            ui.label(
                f"{sconto.descrizione or MANCANTE}: {testo_importo_scritto(sconto.importo)}"
            ).mark("riepilogo-sconto")
        discrepanza = discrepanza_della_bozza(bozza)
        avviso = None if discrepanza is None else testo_discrepanza(discrepanza)
        if avviso is not None:
            ui.label(avviso).classes("text-negative text-bold").mark("bozza-discrepanza")
            # Una discrepanza residua non blocca: l'avviso sta accanto al pulsante.
            ui.label(AVVISO_CONFERMA_CON_DISCREPANZA).classes("text-warning").mark(
                "avviso-conferma"
            )

    with ui.column().mark("bozza"):
        titolo_sezione("Bozza da confermare")
        with ui.row():
            collega(
                ui.select(
                    {c.value: NOMI_CATENA[c] for c in Catena}, label="Catena", value=bozza.catena
                ),
                bozza,
                "catena",
                "campo-catena",
            )
            collega(ui.date_input("Data", value=bozza.data), bozza, "data", "campo-data")
            collega(ui.time_input("Ora", value=bozza.ora), bozza, "ora", "campo-ora")
            collega(ui.input("Totale", value=bozza.totale), bozza, "totale", "campo-totale")

        ui.label("Righe").classes("text-lg")
        righe()
        ui.button("Aggiungi riga", on_click=lambda: aggiungi(bozza.righe, RigaInModifica())).props(
            "flat"
        ).mark("aggiungi-riga")

        ui.label("Sconti di scontrino").classes("text-lg")
        sconti()
        ui.button(
            "Aggiungi sconto di scontrino",
            on_click=lambda: aggiungi(bozza.sconti, ScontoInModifica()),
        ).props("flat").mark("aggiungi-sconto")

        riepilogo()
        bloccata = ui.label().classes("text-negative").mark("conferma-bloccata")
        bloccata.visible = False
        with ui.row():
            _azione_conferma(bozza, contesto, bloccata)
            _azione_scarto(contesto)


def _azione_scarto(contesto: ContestoBozza) -> None:
    """Il pulsante di scarto, accanto alla conferma, con un dialog che chiede conferma.

    Lo scarto elimina l'originale e perde le correzioni: prima l'avviso. Il dialog si chiude
    anche con un clic fuori (Quasar 2.35), e vale come «Annulla». Dopo lo scarto
    `contesto.aggiorna()` ridisegna la pagina con il messaggio della bozza scartata.
    """

    async def scarta() -> None:
        # Nessun `except`: un errore lo gestisce NiceGUI; `CancelledError` si propaga.
        dialogo.close()
        await scarta_bozza(
            contesto.session_factory,
            contesto.storage,
            user_id=contesto.user_id,
            job_id=contesto.job_id,
        )
        await contesto.aggiorna()

    with ui.dialog().mark("dialogo-scarto") as dialogo, ui.card():
        ui.label(AVVISO_SCARTO)
        with ui.row():
            ui.button("Annulla", on_click=dialogo.close).props("flat").mark("scarta-annulla")
            ui.button("Scarta", on_click=scarta).props("color=negative").mark("scarta-conferma")
    ui.button("Scarta la bozza", on_click=dialogo.open).props("flat color=negative").mark("scarta")


def _azione_conferma(bozza: BozzaInModifica, contesto: ContestoBozza, bloccata: ui.label) -> None:
    """Il pulsante di conferma: la bozza come l'ha lasciata l'utente diventa un `Receipt`.

    Prima lo schema `Scontrino`: una violazione blocca e la pagina nomina il campo. Poi la
    conferma: data o ora mancanti bloccano e la pagina dice cosa manca; uno scontrino già
    salvato con la stessa chiave naturale blocca con il messaggio del doppione. Un blocco non
    ridisegna la bozza: le correzioni restano nei campi. Le righe corrette o aggiunte si
    salvano `rivisto`. Dopo la conferma `contesto.aggiorna()` ridisegna la pagina.
    """

    def blocca(messaggio: str) -> None:
        bloccata.text = messaggio
        bloccata.visible = True

    async def conferma() -> None:
        # Nessun `except`: un errore lo gestisce NiceGUI; `CancelledError` si propaga. Il
        # pulsante torna attivo se la conferma non è riuscita (blocco o errore): si riprova.
        letta = leggi_bozza(bozza)
        if isinstance(letta, BozzaNonValida):
            blocca(letta.messaggio)
            return
        pulsante.disable()
        riuscita = False
        try:
            esito = await conferma_bozza(
                contesto.session_factory,
                contesto.storage,
                user_id=contesto.user_id,
                job_id=contesto.job_id,
                scontrino=letta.scontrino,
                stati=letta.stati,
                adesso=contesto.orologio(),
            )
            if isinstance(esito, Bloccata):
                blocca(esito.messaggio)
                return
            riuscita = True
        finally:
            if not riuscita:
                pulsante.enable()
        await contesto.aggiorna()

    pulsante = ui.button("Conferma", on_click=conferma).mark("conferma")
