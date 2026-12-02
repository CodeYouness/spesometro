"""Normalizzazione della riga di scontrino (SPEC §3.3 punto 1, ADR 0021).

Funzione pura: nessun file, nessuna rete, solo libreria standard e `spesometro_core`.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from spesometro_core.enumerazioni import Catena, UnitaBase, UnitaDiVendita


@dataclass(frozen=True)
class Dimensione:
    """Formato stampato sulla riga (SPEC §2.1): multipack `n × q` portato al totale."""

    pezzi: int
    """`n` di un multipack `n × q`; 1 se la riga stampa un formato solo."""
    quantita: Decimal
    """`q` come stampata, nell'`unita` stampata."""
    unita: str
    """Unità stampata, scritta in forma canonica: `g`, `kg`, `ml`, `cl`, `l`."""
    quantita_base: Decimal
    """Totale `n × q` convertito in `unita_base`."""
    unita_base: UnitaBase


@dataclass(frozen=True)
class RigaNormalizzata:
    testo: str
    """Testo confrontato a trigrammi e passato al modello: stesso ingresso, stessa uscita."""
    dimensione: Dimensione | None
    """Solo se stampata sulla riga (la normalizzazione non ne inventa una); mai su una riga a
    peso."""
    unita_di_vendita: UnitaDiVendita | None
    """`peso_variabile` se la quantità ha decimali; `None` se la riga non lo decide (quantità
    intera): lo dice il `Product` abbinato o, per un prodotto nuovo, il modello."""
    non_prodotto: bool
    """Sacchetto, shopper, borsa, cauzione, vuoto a rendere: non si abbina (GLOSSARY)."""

    @property
    def unita_base(self) -> UnitaBase | None:
        """kg per una riga a peso, altrimenti quella del formato stampato; `None` se non si sa."""
        if self.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
            return UnitaBase.KG
        return self.dimensione.unita_base if self.dimensione is not None else None


_UNITA = {
    "g": "g",
    "gr": "g",
    "kg": "kg",
    "ml": "ml",
    "cl": "cl",
    "l": "l",
    "lt": "l",
}
# Unità canonica → (unità base, fattore di conversione).
_CONVERSIONE = {
    "g": (UnitaBase.KG, Decimal("0.001")),
    "kg": (UnitaBase.KG, Decimal(1)),
    "ml": (UnitaBase.L, Decimal("0.001")),
    "cl": (UnitaBase.L, Decimal("0.01")),
    "l": (UnitaBase.L, Decimal(1)),
}
_UNITA_STAMPATA = r"(?P<unita>kg|gr|g|ml|cl|lt|l)"
_QUANTITA = r"(?P<quantita>\d+(?:[.,]\d+)?)"
_PEZZI = r"(?P<pezzi>\d+)"
_PRIMA = r"(?<![a-z0-9])"
_DOPO = r"(?![a-z0-9])"
# Sul testo minuscolo, prima di togliere la punteggiatura («1,5L», «O.O.G70X6»). Un numero senza
# unità («1884», «52X65», «CORICELLI 1») non è un formato. In ordine: vince la prima forma.
_FORME_DIMENSIONE = [
    # 2X125GR, 6X1,5L
    re.compile(_PRIMA + _PEZZI + r"\s*x\s*" + _QUANTITA + r"\s*" + _UNITA_STAMPATA + _DOPO),
    # G70X6: unità prima della quantità, pezzi dopo
    re.compile(_PRIMA + _UNITA_STAMPATA + _QUANTITA + r"\s*x\s*" + _PEZZI + _DOPO),
    # 880GR, 720 GR, 1,5 LT
    re.compile(_PRIMA + _QUANTITA + r"\s*" + _UNITA_STAMPATA + _DOPO),
]

_NON_ALFANUMERICI = re.compile(r"[^a-z0-9]+")

# Abbreviazioni ricavate dalle righe del golden set (`eval/golden/scontrini/`), sul testo già
# ripulito (minuscolo, punteggiatura → spazio). Una chiave può essere di più parole.
# Conad e Iper Lando sono entrambe `altra`: i loro dizionari sono mescolati (limite accettato).
_ABBREVIAZIONI_COMUNI = {
    "biodegrad": "biodegradabile",
    "biograd": "biodegradabile",
    "grec": "greco",
    "moz": "mozzarella",
    "mozz": "mozzarella",
    "ortofr": "ortofrutta",
    "sacch": "sacchetto",
    "yog": "yogurt",
}
_ABBREVIAZIONI_PER_CATENA: dict[Catena, dict[str, str]] = {
    Catena.LIDL: {
        "barr": "barrette",
        "basili": "basilico",
        "bast": "bastoncini",
        "bocc": "bocconcini",
        "bocconci": "bocconcini",
        "caramel": "caramello",
        "controfil": "controfiletto",
        "fetti": "fettine",
        "focac": "focaccia",
        "frumen": "frumento",
        "ga": "gatto",
        "gat": "gatto",
        "it": "italiano",
        "milan": "milanese",
        "millef": "millefiori",
        "min": "minerale",
        "porc": "porcini",
        "poll": "pollo",
        "ps": "parzialmente scremato",
        "roman": "romana",
        "scelt": "scelte",
        "tacch": "tacchino",
        "verd": "verdure",
        "zaffer": "zafferano",
    },
    Catena.ALTRA: {
        "bian": "bianca",
        "ex": "extravergine",
        "o o": "olio oliva",
        "ton": "tonno",
    },
}


# Righe che non sono prodotti (GLOSSARY, «Non prodotto»), sul testo normalizzato, parole intere.
# Le parole generiche valgono per tutte le catene; le altre sono quelle viste nel golden set.
# Il reso di un prodotto stampa il testo del prodotto: non è qui e si abbina come le altre righe.
# Una borsa della spesa è una borsa in ogni catena: anche le voci viste solo su Conad e Iper Lando
# stanno tra le comuni.
_NON_PRODOTTO_COMUNI = (
    "borsa bio",
    "borsa spesa",
    "cauzione",
    "sacchetti",
    "sacchetto",
    "shopper",
    "sportina",
    "sportine",
    "vuoti a rendere",
    "vuoto a rendere",
)
_NON_PRODOTTO_PER_CATENA: dict[Catena, tuple[str, ...]] = {}


def _parole_intere(chiavi: Iterable[str]) -> re.Pattern[str]:
    # Le chiavi più lunghe prima: «o o» non deve perdere contro una chiave di una parola.
    ordinate = sorted(chiavi, key=len, reverse=True)
    return re.compile(r"(?<!\S)(" + "|".join(re.escape(c) for c in ordinate) + r")(?!\S)")


@dataclass(frozen=True)
class _RegoleCatena:
    abbreviazioni: dict[str, str]
    scioglimento: re.Pattern[str]
    non_prodotto: re.Pattern[str]


def _regole(catena: Catena) -> _RegoleCatena:
    abbreviazioni = _ABBREVIAZIONI_COMUNI | _ABBREVIAZIONI_PER_CATENA.get(catena, {})
    non_prodotto = _NON_PRODOTTO_COMUNI + _NON_PRODOTTO_PER_CATENA.get(catena, ())
    return _RegoleCatena(
        abbreviazioni=abbreviazioni,
        scioglimento=_parole_intere(abbreviazioni),
        non_prodotto=_parole_intere(non_prodotto),
    )


_REGOLE = {catena: _regole(catena) for catena in Catena}


def _forma_canonica(dimensione: Dimensione) -> str:
    """Il formato com'è scritto nel testo normalizzato: `2x125g`, `1,5l`."""
    quantita = format(dimensione.quantita.normalize(), "f").replace(".", ",")
    prefisso = f"{dimensione.pezzi}x" if dimensione.pezzi > 1 else ""
    return f"{prefisso}{quantita}{dimensione.unita}"


def _leggi_dimensione(testo: str) -> tuple[Dimensione, re.Match[str]] | None:
    for forma in _FORME_DIMENSIONE:
        trovata = forma.search(testo)
        if trovata is None:
            continue
        gruppi = trovata.groupdict()
        pezzi = int(gruppi.get("pezzi") or 1)
        quantita = Decimal(gruppi["quantita"].replace(",", "."))
        unita = _UNITA[gruppi["unita"]]
        unita_base, fattore = _CONVERSIONE[unita]
        dimensione = Dimensione(
            pezzi=pezzi,
            quantita=quantita,
            unita=unita,
            quantita_base=pezzi * quantita * fattore,
            unita_base=unita_base,
        )
        return dimensione, trovata
    return None


def _pulisci(testo: str, regole: _RegoleCatena) -> str:
    """Punteggiatura → spazio, poi abbreviazioni sciolte in un solo passaggio."""
    ripulito = _NON_ALFANUMERICI.sub(" ", testo).strip()
    return regole.scioglimento.sub(lambda trovata: regole.abbreviazioni[trovata[1]], ripulito)


def normalizza_riga(testo_grezzo: str, catena: Catena, quantita: Decimal) -> RigaNormalizzata:
    regole = _REGOLE[catena]
    minuscolo = (
        unicodedata.normalize("NFKD", testo_grezzo).encode("ascii", "ignore").decode().lower()
    )
    letta = _leggi_dimensione(minuscolo)
    if letta is None:
        dimensione = None
        parti = [_pulisci(minuscolo, regole)]
    else:
        dimensione, trovata = letta
        parti = [
            _pulisci(minuscolo[: trovata.start()], regole),
            _forma_canonica(dimensione),
            _pulisci(minuscolo[trovata.end() :], regole),
        ]
    # «Con decimali» sul valore: `receipt_line.quantita` è NUMERIC(10,3) e torna sempre «1.000».
    a_peso = quantita != quantita.to_integral_value()
    testo = " ".join(p for p in parti if p)
    return RigaNormalizzata(
        testo=testo,
        dimensione=None if a_peso else dimensione,
        unita_di_vendita=UnitaDiVendita.PESO_VARIABILE if a_peso else None,
        non_prodotto=regole.non_prodotto.search(testo) is not None,
    )
