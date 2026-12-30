"""La bozza di uno scontrino: ciò che il modello ha letto, da confermare o correggere.

Due viste. Se la somma torna e data e ora ci sono (`conferma_rapida`), quella breve: le righe in
sola lettura e «Conferma»; «Correggi qualcosa» apre al suo posto quella completa, senza ritorno.
Altrimenti subito la completa, con in cima ciò che manca. Tutte e due confermano da
`conferma_dalla_pagina` e portano al riepilogo.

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
`scarta-conferma`, `scarta-annulla` (`<n>` è la posizione, da 1); `bozza-manca`, `data-oggi`.
Vista breve: `bozza-breve`, `riga-letta`, `conferma-rapida`, `apri-correzione`.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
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
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.coda import FabbricaSessioni
from sqlalchemy.exc import SQLAlchemyError

from spesometro_web.orologio import Orologio
from spesometro_web.salvataggio.conferma import (
    Bloccata,
    Confermata,
    conferma_bozza,
    scarta_bozza,
)
from spesometro_web.stile.componenti import bottone_primario, link_azione, titolo_sezione
from spesometro_web.storage import Storage

log = logging.getLogger(__name__)

PREFISSO_RIEPILOGO = "/scontrini/salvato/"
MESSAGGIO_NON_SALVATO = "Non riesco a salvare adesso. Riprova tra poco."
MESSAGGIO_NON_LETTO = "Non riesco a leggere i dati: riprova tra poco."
TESTO_SOMMA_TORNA = "La somma delle righe torna con il totale."
TESTO_MANCA_DATA = "Manca la data: scrivila com'è sullo scontrino."
TESTO_MANCA_ORA = "Manca l'ora."
TESTO_NON_TORNA = "La somma non torna con il totale: controlla le righe qui sotto."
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


def percorso_riepilogo(receipt_id: uuid.UUID) -> str:
    return f"{PREFISSO_RIEPILOGO}{receipt_id}"


def conferma_rapida(scontrino: Scontrino) -> bool:
    """La bozza si può confermare senza guardarla riga per riga: data e ora lette, almeno una
    riga, somma uguale al totale."""
    return (
        scontrino.data is not None
        and scontrino.ora is not None
        and bool(scontrino.righe)
        and discrepanza_somma_totale(scontrino) == 0
    )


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


def testo_catena_e_data(catena: str, quando: datetime) -> str:
    """«Lidl · 28/12/2026, 18:42»."""
    return f"{NOMI_CATENA[Catena(catena)]} · {quando.strftime('%d/%m/%Y, %H:%M')}"


def testo_righe_e_totale(righe: int, totale: Decimal) -> str:
    return f"{righe} {'riga' if righe == 1 else 'righe'} · totale {euro(totale)}"


def testo_mancanti(bozza: BozzaInModifica) -> str:
    """In cima alla vista completa: ciò che manca, da scrivere a mano, o che non torna; vuoto se
    è tutto a posto."""
    mancanti = []
    if not bozza.data.strip():
        mancanti.append(TESTO_MANCA_DATA)
    if not bozza.ora.strip():
        mancanti.append(TESTO_MANCA_ORA)
    if discrepanza_della_bozza(bozza):
        mancanti.append(TESTO_NON_TORNA)
    return " ".join(mancanti)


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
    """Disegna la bozza nel contenitore corrente: la vista breve se `conferma_rapida`."""
    scontrino = scontrino_della_bozza(risultato)
    if not conferma_rapida(scontrino):
        _vista_completa(scontrino, contesto)
        return
    area = ui.column().classes("w-full")

    def correggi() -> None:
        area.clear()
        with area:
            _vista_completa(scontrino, contesto)

    with area:
        _vista_breve(scontrino, contesto, correggi)


def _vista_breve(
    scontrino: Scontrino, contesto: ContestoBozza, correggi: Callable[[], None]
) -> None:
    assert scontrino.data is not None and scontrino.ora is not None  # `conferma_rapida`
    quando = datetime.combine(scontrino.data, scontrino.ora)
    with ui.column().classes("w-full gap-4 sc-bozza-breve").mark("bozza-breve"):
        titolo_sezione("Scontrino letto")
        with ui.column().classes("gap-0"):
            ui.label(testo_catena_e_data(scontrino.catena.value, quando))
            ui.label(testo_righe_e_totale(len(scontrino.righe), scontrino.totale))
        ui.label(TESTO_SOMMA_TORNA)
        bloccata = _etichetta_bloccata()
        with ui.row().classes("items-center gap-4"):
            # `stati=None`: nessuna riga toccata, tutte `auto`.
            # Aprire la correzione a conferma in corso farebbe correggere uno scontrino già salvato.
            correzione = link_azione("Correggi qualcosa", correggi).mark("apri-correzione")
            _bottone_conferma(
                lambda: (scontrino, None), contesto, bloccata, "conferma-rapida", correzione
            ).move(target_index=0)
            _azione_scarto(contesto, breve=True)
        with ui.element("div").classes("sc-carta"):
            for riga in scontrino.righe:
                _riga_letta(riga.testo_grezzo, euro(riga.prezzo))
                if riga.sconto:
                    _riga_letta("Sconto", f"−{euro(riga.sconto)}")
            for sconto in scontrino.sconti_scontrino:
                _riga_letta(sconto.descrizione, f"−{euro(sconto.importo)}")


def _riga_letta(testo: str, importo: str) -> None:
    with ui.element("div").classes("sc-registro-riga sc-riga-letta").mark("riga-letta"):
        ui.label(testo)
        ui.label(importo).classes("sc-mono sc-destra")


def _vista_completa(scontrino: Scontrino, contesto: ContestoBozza) -> None:
    """La bozza da correggere.

    La bozza in modifica è lo stato di questa pagina: né il `Job` né il database cambiano
    prima della conferma. Ogni modifica ridisegna il riepilogo e la discrepanza; aggiungere o
    togliere una riga o uno sconto ridisegna anche l'elenco. `contesto` è per le azioni.
    """
    bozza = bozza_in_modifica(scontrino)

    def cambiato() -> None:
        bloccata.visible = False
        mostra_mancanti()
        riepilogo.refresh()

    def mostra_mancanti() -> None:
        mancanti.text = testo_mancanti(bozza)
        mancanti.visible = bool(mancanti.text)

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
        mancanti = ui.label().classes("text-negative text-bold").mark("bozza-manca")
        mostra_mancanti()
        with ui.row().classes("items-center"):
            collega(
                ui.select(
                    {c.value: NOMI_CATENA[c] for c in Catena}, label="Catena", value=bozza.catena
                ),
                bozza,
                "catena",
                "campo-catena",
            )
            campo_data = ui.date_input("Data", value=bozza.data)
            collega(campo_data, bozza, "data", "campo-data")
            if scontrino.data is None:
                # Una scelta della persona, non una deduzione (SPEC §2.5).
                link_azione(
                    "Oggi",
                    lambda: campo_data.set_value(oggi_in_italia(contesto.orologio()).isoformat()),
                ).mark("data-oggi")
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
        bloccata = _etichetta_bloccata()
        with ui.row():
            _bottone_conferma(lambda: _da_confermare(bozza), contesto, bloccata, "conferma")
            _azione_scarto(contesto)


def _azione_scarto(contesto: ContestoBozza, *, breve: bool = False) -> None:
    """Il pulsante di scarto (un link «Scarta» nella vista breve), accanto alla conferma, con
    un dialog che chiede conferma.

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
    if breve:
        link_azione("Scarta", dialogo.open).mark("scarta")
        return
    ui.button("Scarta la bozza", on_click=dialogo.open).props("flat color=negative").mark("scarta")


def _etichetta_bloccata() -> ui.label:
    """Perché la conferma non è riuscita: si vede solo allora."""
    bloccata = ui.label().classes("text-negative").props('role="alert"').mark("conferma-bloccata")
    bloccata.visible = False
    return bloccata


type DaConfermare = tuple[Scontrino, Sequence[StatoProvenienza] | None]


def _da_confermare(bozza: BozzaInModifica) -> DaConfermare | str:
    """La bozza come l'ha lasciata l'utente, o il messaggio coi campi da correggere. Le righe
    corrette o aggiunte si salvano `rivisto`."""
    letta = leggi_bozza(bozza)
    if isinstance(letta, BozzaNonValida):
        return letta.messaggio
    return letta.scontrino, letta.stati


async def conferma_dalla_pagina(
    contesto: ContestoBozza, scontrino: Scontrino, stati: Sequence[StatoProvenienza] | None
) -> str | None:
    """L'unico punto da cui le due viste confermano. Salvato lo scontrino porta al riepilogo; se
    la bozza nel frattempo si è chiusa ridisegna la pagina. Restituisce il messaggio per l'utente
    se la conferma non è riuscita: data o ora mancanti, doppione, un tetto, il database giù."""
    try:
        esito = await conferma_bozza(
            contesto.session_factory,
            contesto.storage,
            user_id=contesto.user_id,
            job_id=contesto.job_id,
            scontrino=scontrino,
            stati=stati,
            adesso=contesto.orologio(),
        )
    except (SQLAlchemyError, OSError) as errore:  # `CancelledError` passa
        log.warning("Conferma non riuscita: %s", type(errore).__name__)
        return MESSAGGIO_NON_SALVATO
    if isinstance(esito, Bloccata):
        return esito.messaggio
    if isinstance(esito, Confermata):
        # Qui S6-3 registra l'azione «bozza confermata».
        ui.navigate.to(percorso_riepilogo(esito.receipt_id))
        return None
    await contesto.aggiorna()
    return None


def _bottone_conferma(
    leggi: Callable[[], DaConfermare | str],
    contesto: ContestoBozza,
    bloccata: ui.label,
    marker: str,
    correzione: ui.button | None = None,
) -> ui.button:
    """Il tasto «Conferma». Insieme a `correzione`, se c'è, si spegne al primo tocco e torna
    attivo solo se la conferma non è riuscita: il blocco non ridisegna la bozza, le correzioni
    restano nei campi."""

    async def conferma() -> None:
        bloccata.visible = False
        letta = leggi()
        if isinstance(letta, str):
            messaggio: str | None = letta
        else:
            tasti = [t for t in (pulsante, correzione) if t is not None]
            for tasto in tasti:
                tasto.disable()
            riuscita = False
            try:
                messaggio = await conferma_dalla_pagina(contesto, *letta)
                riuscita = messaggio is None
            finally:
                if not riuscita:
                    for tasto in tasti:
                        tasto.enable()
        if messaggio is not None:
            bloccata.text = messaggio
            bloccata.visible = True

    pulsante = bottone_primario("Conferma", conferma).mark(marker)
    return pulsante
