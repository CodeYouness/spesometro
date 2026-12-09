"""Scenario sintetico dell'account demo (spec `account-demo`, ADR 0028).

Una coppia che fa la spesa da Lidl ogni settimana e una volta al mese da Eurospin e da Coop, per
4 mesi che finiscono ieri, su 35 gruppi; più tre volantini della settimana di `oggi` con offerte
scritte apposta per mostrare ogni caso del percorso demo (verdetti, carta fedeltà,
multi-acquisto, prezzo anomalo, «da verificare», soglia di viaggio, scorta extra, «prezzo
sconosciuto»). Nomi generici, nessuna marca reale, nessun dato reale (ADR 0011).

Funzione pura: nessuna sessione, nessun I/O, nessun orologio. Stesso `oggi`, stesso scenario:
gli id sono `uuid5` di chiavi leggibili e le oscillazioni dei prezzi vengono da `crc32`, non da
`random`. Le date sono relative a `oggi`: la spesa Lidl cade sempre 4 giorni prima del seed,
così lo stato del magazzino non dipende dal giorno della settimana in cui si lancia il seed.
"""

import hashlib
import uuid
import zlib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from spesometro_core import (
    Attributo,
    Catena,
    CondizioneOfferta,
    TipoDurata,
    TipoEsclusione,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.normalizzazione import normalizza_riga

# Namespace fisso degli id della demo: rigenerare la demo dà gli stessi id.
NAMESPACE_DEMO = uuid.UUID("5e6d0a7c-2f1b-5c3e-9d4a-0de70de70de7")

# Storico: 4 mesi che finiscono ieri. Il viaggio più vecchio è a 118 giorni (`EUROSPIN`).
STORICO_GIORNI = 120
# Giorni prima di `oggi` delle spese, per catena. Lidl ogni 7 giorni (17 spese); Eurospin e Coop
# ogni 28, in settimane diverse. Nessun giorno in comune tra le catene.
LIDL = tuple(4 + 7 * k for k in range(17))  # 4, 11, …, 116
EUROSPIN = tuple(6 + 28 * k for k in range(5))  # 6, 34, 62, 90, 118
COOP = tuple(20 + 28 * k for k in range(4))  # 20, 48, 76, 104
_GIORNI = {Catena.LIDL: LIDL, Catena.EUROSPIN: EUROSPIN, Catena.COOP: COOP}
_ORA = {Catena.LIDL: 18, Catena.EUROSPIN: 10, Catena.COOP: 11}

INSEGNA_COOP = "Coop"

_CENTESIMO = Decimal("0.01")
_GRAMMO = Decimal("0.001")
D = Decimal


def id_demo(chiave: str) -> uuid.UUID:
    """L'id stabile di un oggetto dello scenario, dalla sua chiave leggibile."""
    return uuid.uuid5(NAMESPACE_DEMO, chiave)


def _oscillazione(chiave: str) -> int:
    """Un intero tra −2 e 2, deterministico (crc32, non `hash()`, che cambia tra processi)."""
    return zlib.crc32(chiave.encode()) % 5 - 2


def _euro(valore: Decimal) -> Decimal:
    return valore.quantize(_CENTESIMO, ROUND_HALF_UP)


# --- Dataclass dello scenario -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Gruppo:
    id: uuid.UUID
    chiave: str
    nome: str
    categoria: Categoria
    unita_base: UnitaBase
    formato_riferimento: Decimal | None
    tipo_durata: TipoDurata
    durata_tipica_giorni: int | None


@dataclass(frozen=True, slots=True)
class Prodotto:
    id: uuid.UUID
    group_id: uuid.UUID
    nome: str
    unita_di_vendita: UnitaDiVendita
    dimensione_originale_quantita: Decimal | None
    dimensione_originale_unita: str | None
    dimensione_base: Decimal | None
    unita_base: UnitaBase
    attributi: tuple[Attributo, ...]
    attributi_verificati: bool
    dimensione_stimata: bool


@dataclass(frozen=True, slots=True)
class Alias:
    id: uuid.UUID
    product_id: uuid.UUID
    catena: Catena
    testo_grezzo: str
    testo_normalizzato: str
    # `None`: abbinamento rivisto. Un valore: abbinamento `auto` del matching, in revisione.
    confidenza: Decimal | None = None


@dataclass(frozen=True, slots=True)
class RigaScontrino:
    id: uuid.UUID
    product_id: uuid.UUID
    testo_grezzo: str
    quantita: Decimal  # pezzi, o kg a peso variabile
    prezzo: Decimal  # totale di riga prima dello sconto
    sconto: Decimal


@dataclass(frozen=True, slots=True)
class Scontrino:
    id: uuid.UUID
    catena: Catena
    data_ora: datetime
    totale: Decimal  # somma di (prezzo − sconto) delle righe
    righe: tuple[RigaScontrino, ...]


@dataclass(frozen=True, slots=True)
class Offerta:
    id: uuid.UUID
    chiave: str
    testo_grezzo: str
    group_id: uuid.UUID | None
    product_id: uuid.UUID | None
    prezzo_confezione: Decimal
    prezzo_unitario: Decimal | None
    unita: UnitaBase | None
    confezione_quantita: Decimal | None
    confezione_unita: UnitaBase | None
    prezzo_barrato: Decimal | None
    sconto_dichiarato: Decimal | None  # percentuale
    condizione: CondizioneOfferta = CondizioneOfferta.NESSUNA
    quantita_minima: int | None = None
    limite_pezzi: int | None = None


@dataclass(frozen=True, slots=True)
class Volantino:
    id: uuid.UUID
    catena: Catena
    insegna: str | None
    validita_da: date
    validita_a: date
    sha256: str
    offerte: tuple[Offerta, ...]


@dataclass(frozen=True, slots=True)
class Preferenze:
    catena_abituale: Catena | None
    carte_fedelta: tuple[Catena, ...]
    insegna_coop: str | None
    risparmio_minimo_per_negozio: Decimal
    max_negozi: int
    scorta_sconto_minimo: Decimal
    scorta_budget: Decimal


@dataclass(frozen=True, slots=True)
class Esclusione:
    attributo: Attributo
    tipo: TipoEsclusione


@dataclass(frozen=True, slots=True)
class Scenario:
    oggi: date
    gruppi: tuple[Gruppo, ...]
    prodotti: tuple[Prodotto, ...]
    alias: tuple[Alias, ...]
    scontrini: tuple[Scontrino, ...]
    volantini: tuple[Volantino, ...]
    preferenze: Preferenze
    esclusioni: tuple[Esclusione, ...]


# --- Catalogo e abitudini -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Voce:
    """Un gruppo con il suo unico prodotto e come lo compra la coppia.

    `lidl`: quali spese Lidl (indice k della spesa a `LIDL[k]` giorni): `W` tutte, `B0`/`B1` le
    pari/dispari (ogni 2 settimane), `M0`…`M3` una ogni 4 (k % 4), `""` nessuna. `eurospin` e
    `coop`: gli indici delle spese mensili in quelle catene. `quantita`: pezzi, o kg a peso
    variabile. `prezzo`: Lidl, per pezzo o per kg; le altre catene lo moltiplicano per il loro
    fattore. `testi`: il testo grezzo dello scontrino per catena.
    """

    chiave: str
    nome_gruppo: str
    categoria: Categoria
    unita_base: UnitaBase
    nome_prodotto: str
    dimensione: tuple[Decimal, str, Decimal] | None  # (quantità stampata, unità, in unita_base)
    lidl: str
    eurospin: tuple[int, ...]
    coop: tuple[int, ...]
    quantita: Decimal
    prezzo: Decimal
    testi: dict[Catena, str]
    fattore_eurospin: Decimal = D("1.08")
    fattore_coop: Decimal = D("1.18")
    peso_variabile: bool = False
    dimensione_stimata: bool = False
    attributi: tuple[Attributo, ...] = ()
    attributi_verificati: bool = True
    promo: bool = False  # ogni tanto una riga scontata (fuori dal prezzo di riferimento)


L, E, C = Catena.LIDL, Catena.EUROSPIN, Catena.COOP
A = Attributo
K = Categoria

# Da comprare il giorno del seed (livello 1): `W` (ultima spesa a 4 giorni), `B1` (a 11), `M3`
# (a 25). Non da comprare: `B0`, `M0`–`M2`, solo Eurospin o solo Coop. Più due gruppi con un
# solo acquisto (livello 0, «storico insufficiente») e uno comprato due volte in 5 giorni.
# fmt: off
VOCI: tuple[_Voce, ...] = (
    # 2 L a settimana da Lidl più qualche litro da Eurospin, ma non nell'ultima spesa (a 6
    # giorni): in lista resta sotto i 4 L anche il giorno dopo il seed (rifiniture 10).
    _Voce("latte", "Latte parzialmente scremato UHT", K.LATTE_E_PANNA, UnitaBase.L,
          "Latte parzialmente scremato UHT 1 L", (D(1), "l", D(1)),
          "W", (1, 2, 3, 4), (), D(2), D("1.09"),
          {L: "LATTE PS UHT 1L", E: "LATTE P.S. UHT LT1", C: "LATTE PARZ.SCREM. UHT 1 L"},
          fattore_eurospin=D("1.05"), attributi=(A.LATTOSIO,)),
    _Voce("pane", "Pane fresco", K.PANE_FRESCO, UnitaBase.PEZZO,
          "Filone di pane", None,
          "W", (0, 1, 2, 3, 4), (), D(1), D("1.60"),
          {L: "FILONE PANE", E: "PANE FILONE PZ"}, attributi=(A.GLUTINE,)),
    _Voce("uova", "Uova medie", K.UOVA, UnitaBase.PEZZO,
          "Uova medie da allevamento a terra x6", None,
          "B1", (), (), D(1), D("1.89"),
          {L: "UOVA MEDIE X6 TERRA"}),
    _Voce("pasta", "Pasta di semola", K.PASTA_RISO_E_CEREALI, UnitaBase.KG,
          "Spaghetti di semola 500 g", (D(500), "g", D("0.5")),
          "W", (), (), D(2), D("0.89"),
          {L: "SPAGHETTI SEMOLA 500G"}, attributi=(A.GLUTINE,)),
    _Voce("riso", "Riso", K.PASTA_RISO_E_CEREALI, UnitaBase.KG,
          "Riso carnaroli 1 kg", (D(1), "kg", D(1)),
          "M1", (), (), D(1), D("2.49"),
          {L: "RISO CARNAROLI 1KG"}),
    _Voce("passata", "Passata di pomodoro", K.CONSERVE_E_SUGHI, UnitaBase.KG,
          "Passata di pomodoro 700 g", (D(700), "g", D("0.7")),
          "B0", (), (), D(2), D("0.79"),
          {L: "PASSATA POMOD. 700G"}),
    _Voce("olio", "Olio extravergine di oliva", K.OLIO_ACETO_E_CONDIMENTI, UnitaBase.L,
          "Olio extravergine di oliva 1 L", (D(1), "l", D(1)),
          "M3", (), (), D(1), D("7.49"),
          {L: "OLIO EVO 1L"}),
    _Voce("caffe", "Caffè macinato", K.CAFFE_E_TE, UnitaBase.KG,
          "Caffè macinato per moka 250 g", (D(250), "g", D("0.25")),
          "B1", (), (), D(2), D("2.99"),
          {L: "CAFFE MACINATO MOKA 250G"}),
    _Voce("biscotti", "Biscotti frollini", K.COLAZIONE_DOLCI_E_SNACK, UnitaBase.KG,
          "Biscotti frollini 350 g", (D(350), "g", D("0.35")),
          "M3", (), (), D(2), D("1.39"),
          {L: "FROLLINI 350G"},
          # Attributi proposti e mai confermati: con l'allergia alla frutta a guscio le sue
          # offerte sono «da verificare» (fail-closed, SPEC §2.3).
          attributi=(A.GLUTINE,), attributi_verificati=False),
    _Voce("yogurt", "Yogurt bianco", K.YOGURT_E_DESSERT, UnitaBase.PEZZO,
          "Yogurt bianco intero 4x125 g", None,
          "W", (), (0, 1, 2, 3), D(2), D("1.29"),
          {L: "YOGURT BIANCO 4X125", C: "YOG.BIANCO INTERO 4X125G"},
          attributi=(A.LATTOSIO,), promo=True),
    _Voce("mozzarella", "Mozzarella", K.FORMAGGI, UnitaBase.KG,
          "Mozzarella 125 g", (D(125), "g", D("0.125")),
          "B0", (), (), D(2), D("0.79"),
          {L: "MOZZARELLA 125G"}, attributi=(A.LATTOSIO,)),
    _Voce("grattugiato", "Formaggio grattugiato", K.FORMAGGI, UnitaBase.KG,
          "Formaggio grattugiato stagionato", (D(100), "g", D("0.1")),
          "W", (), (), D(1), D("1.99"),
          {L: "FORMAGG. GRATTUG."},
          # Formato proposto dal modello, mai confermato: le quantità contano nel magazzino ma
          # il prezzo resta fuori da `price_observation` (ADR 0021) → «prezzo sconosciuto».
          dimensione_stimata=True, attributi=(A.LATTOSIO,)),
    _Voce("prosciutto", "Prosciutto cotto a fette", K.SALUMI, UnitaBase.KG,
          "Prosciutto cotto a fette 120 g", (D(120), "g", D("0.12")),
          "W", (), (0, 1, 2, 3), D(1), D("1.69"),
          {L: "PROSC.COTTO FETTE 120G", C: "PROSCIUTTO COTTO 120 G"},
          attributi=(A.MAIALE, A.CARNE)),
    _Voce("pollo", "Petto di pollo", K.CARNE_FRESCA, UnitaBase.KG,
          "Petto di pollo a fette 400 g", (D(400), "g", D("0.4")),
          "W", (), (), D(2), D("3.59"),
          {L: "PETTO POLLO FETTE 400G"}, attributi=(A.CARNE,), promo=True),
    _Voce("macinato", "Macinato di bovino", K.CARNE_FRESCA, UnitaBase.KG,
          "Macinato di bovino 500 g", (D(500), "g", D("0.5")),
          "W", (), (), D(1), D("4.49"),
          {L: "MACINATO BOVINO 500G"}, attributi=(A.CARNE,)),
    _Voce("banane", "Banane", K.FRUTTA, UnitaBase.KG,
          "Banane", None,
          "W", (0, 1, 2, 3, 4), (), D("1.1"), D("1.49"),
          {L: "BANANE", E: "BANANE KG"}, fattore_eurospin=D("1.04"), peso_variabile=True),
    _Voce("mele", "Mele", K.FRUTTA, UnitaBase.KG,
          "Mele", None,
          "B0", (), (), D("1.5"), D("1.99"),
          {L: "MELE GOLDEN"}, peso_variabile=True),
    _Voce("insalata", "Insalata in busta", K.VERDURA, UnitaBase.PEZZO,
          "Insalata mista in busta", None,
          "B0", (), (), D(1), D("0.99"),
          {L: "INSALATA MISTA BUSTA"}),
    _Voce("pomodori", "Pomodori", K.VERDURA, UnitaBase.KG,
          "Pomodori", None,
          "B0", (), (), D("0.8"), D("2.49"),
          {L: "POMODORI"}, peso_variabile=True),
    _Voce("patate", "Patate", K.VERDURA, UnitaBase.KG,
          "Patate a pasta gialla 2 kg", (D(2), "kg", D(2)),
          "M0", (), (), D(1), D("1.79"),
          {L: "PATATE GIALLE 2KG"}),
    _Voce("acqua", "Acqua naturale", K.ACQUA_E_BIBITE, UnitaBase.L,
          "Acqua naturale 6x1,5 L", (D(9), "l", D(9)),
          "W", (), (), D(1), D("1.74"),
          {L: "ACQUA NAT. 6X1,5L"}),
    _Voce("detersivo", "Detersivo piatti", K.PULIZIA_DELLA_CASA, UnitaBase.PEZZO,
          "Detersivo per piatti al limone", None,
          "M2", (), (), D(1), D("1.29"),
          {L: "DETERS. PIATTI LIMONE"}),
    _Voce("carta_igienica", "Carta igienica", K.CARTA_E_MONOUSO, UnitaBase.PEZZO,
          "Carta igienica 8 rotoli", None,
          "M1", (), (), D(1), D("2.99"),
          {L: "CARTA IGIEN. 8 ROTOLI"}),
    _Voce("burro", "Burro", K.BURRO_E_MARGARINA, UnitaBase.KG,
          "Burro 250 g", (D(250), "g", D("0.25")),
          "M1", (), (), D(1), D("2.29"),
          {L: "BURRO 250G"}, attributi=(A.LATTOSIO,)),
    _Voce("tonno", "Tonno all'olio", K.CONSERVE_E_SUGHI, UnitaBase.KG,
          "Tonno all'olio di oliva 3x80 g", (D(240), "g", D("0.24")),
          "B0", (), (), D(1), D("2.79"),
          {L: "TONNO OLIO OLIVA 3X80G"}, attributi=(A.PESCE,)),
    _Voce("zucchine", "Zucchine", K.VERDURA, UnitaBase.KG,
          "Zucchine", None,
          "B0", (), (), D("0.7"), D("1.99"),
          {L: "ZUCCHINE"}, peso_variabile=True),
    _Voce("carote", "Carote", K.VERDURA, UnitaBase.KG,
          "Carote 1 kg", (D(1), "kg", D(1)),
          "M2", (), (), D(1), D("0.99"),
          {L: "CAROTE 1KG"}),
    _Voce("cipolle", "Cipolle", K.VERDURA, UnitaBase.KG,
          "Cipolle dorate 1 kg", (D(1), "kg", D(1)),
          "M0", (), (), D(1), D("1.29"),
          {L: "CIPOLLE DORATE 1KG"}),
    _Voce("arance", "Arance", K.FRUTTA, UnitaBase.KG,
          "Arance da tavola", None,
          "", (), (0, 1, 2, 3), D("1.5"), D("1.89"),
          {C: "ARANCE TAVOLA KG"}, fattore_coop=D(1), peso_variabile=True),
    _Voce("succo", "Succo di frutta", K.ACQUA_E_BIBITE, UnitaBase.L,
          "Succo di pesca 1 L", (D(1), "l", D(1)),
          "", (0, 1, 2, 3, 4), (), D(2), D("1.19"),
          {E: "SUCCO PESCA 1L"}, fattore_eurospin=D(1)),
    _Voce("piselli", "Piselli surgelati", K.SURGELATI, UnitaBase.KG,
          "Piselli fini surgelati 450 g", (D(450), "g", D("0.45")),
          "M2", (), (), D(1), D("1.49"),
          {L: "PISELLI FINI SURG. 450G"}),
    _Voce("dentifricio", "Dentifricio", K.IGIENE_PERSONALE, UnitaBase.PEZZO,
          "Dentifricio al fluoro 75 ml", None,
          "", (), (0, 2), D(1), D("1.49"),
          {C: "DENTIFRICIO FLUORO 75ML"}, fattore_coop=D(1)),
)

# Acquisti singoli o ravvicinati: (chiave, [(catena, indice della spesa)]).
VOCI_A_PARTE: tuple[_Voce, ...] = (
    _Voce("ricotta", "Ricotta", K.FORMAGGI, UnitaBase.KG,
          "Ricotta vaccina 250 g", (D(250), "g", D("0.25")),
          "", (), (), D(1), D("1.19"),
          {L: "RICOTTA VACCINA 250G"}, attributi=(A.LATTOSIO,)),
    _Voce("cioccolato", "Cioccolato fondente", K.COLAZIONE_DOLCI_E_SNACK, UnitaBase.PEZZO,
          "Tavoletta di cioccolato fondente 100 g", None,
          "", (), (), D(2), D("1.39"),
          {C: "CIOCCOLATO FONDENTE 100G"}, fattore_coop=D(1)),
    _Voce("lenticchie", "Lenticchie secche", K.PASTA_RISO_E_CEREALI, UnitaBase.KG,
          "Lenticchie secche 500 g", (D(500), "g", D("0.5")),
          "", (), (), D(1), D("1.29"),
          {L: "LENTICCHIE SECCHE 500G", E: "LENTICCHIE 500 G"}, fattore_eurospin=D(1)),
)
_SPESE_A_PARTE: dict[str, tuple[tuple[Catena, int], ...]] = {
    "ricotta": ((L, 1),),  # una sola spesa, a 11 giorni
    "cioccolato": ((C, 1),),  # una sola spesa, a 48 giorni
    "lenticchie": ((L, 1), (E, 0)),  # a 11 e a 6 giorni: meno di 7 giorni, resta al livello 0
    # Una confezione da 9 L a settimana, ma non nelle ultime due spese (a 4 e 11 giorni): l'acqua
    # è «probabilmente finita» e in lista vanno 14 giorni di consumo, 18 L esatti, cioè le due
    # confezioni dell'offerta Eurospin (rifiniture 10).
    "acqua": tuple((L, k) for k in range(2, len(LIDL))),
}
# fmt: on


def _spese_della_voce(v: _Voce) -> list[tuple[Catena, int]]:
    """(catena, indice della spesa) in cui la voce compare."""
    if v.chiave in _SPESE_A_PARTE:
        return list(_SPESE_A_PARTE[v.chiave])
    spese: list[tuple[Catena, int]] = []
    for k in range(len(LIDL)):
        if (
            v.lidl == "W"
            or (v.lidl.startswith("B") and k % 2 == int(v.lidl[1]))
            or (v.lidl.startswith("M") and k % 4 == int(v.lidl[1]))
        ):
            spese.append((L, k))
    spese += [(E, i) for i in v.eurospin]
    spese += [(C, i) for i in v.coop]
    return spese


def _tutte_le_voci() -> tuple[_Voce, ...]:
    return VOCI + VOCI_A_PARTE


def _gruppo(v: _Voce) -> Gruppo:
    durata = CATEGORIE[v.categoria]
    return Gruppo(
        id=id_demo(f"gruppo/{v.chiave}"),
        chiave=v.chiave,
        nome=v.nome_gruppo,
        categoria=v.categoria,
        unita_base=v.unita_base,
        formato_riferimento=None if v.dimensione is None else v.dimensione[2],
        tipo_durata=durata.tipo_durata,
        durata_tipica_giorni=durata.durata_tipica_giorni,
    )


def _prodotto(v: _Voce) -> Prodotto:
    return Prodotto(
        id=id_demo(f"prodotto/{v.chiave}"),
        group_id=id_demo(f"gruppo/{v.chiave}"),
        nome=v.nome_prodotto,
        unita_di_vendita=(
            UnitaDiVendita.PESO_VARIABILE if v.peso_variabile else UnitaDiVendita.PEZZO
        ),
        dimensione_originale_quantita=None if v.dimensione is None else v.dimensione[0],
        dimensione_originale_unita=None if v.dimensione is None else v.dimensione[1],
        dimensione_base=None if v.dimensione is None else v.dimensione[2],
        unita_base=v.unita_base,
        attributi=v.attributi,
        attributi_verificati=v.attributi_verificati,
        dimensione_stimata=v.dimensione_stimata,
    )


# Abbinamenti lasciati al matching, a confidenza media (tra 0,40 e 0,85): la coda di revisione
# della demo non è vuota (rifiniture 10). Testi di Eurospin e Coop, diversi da quelli Lidl.
ALIAS_IN_REVISIONE: dict[tuple[str, Catena], Decimal] = {
    ("lenticchie", E): D("0.64"),
    ("yogurt", C): D("0.72"),
    ("latte", E): D("0.78"),
    ("prosciutto", C): D("0.81"),
}


def _alias(v: _Voce) -> list[Alias]:
    return [
        Alias(
            id=id_demo(f"alias/{v.chiave}/{catena.value}"),
            product_id=id_demo(f"prodotto/{v.chiave}"),
            catena=catena,
            testo_grezzo=testo,
            testo_normalizzato=normalizza_riga(testo, catena, D(1)).testo,
            confidenza=ALIAS_IN_REVISIONE.get((v.chiave, catena)),
        )
        for catena, testo in v.testi.items()
    ]


def _fattore(v: _Voce, catena: Catena) -> Decimal:
    if catena is E:
        return v.fattore_eurospin
    if catena is C:
        return v.fattore_coop
    return D(1)


def _riga(v: _Voce, catena: Catena, indice: int) -> RigaScontrino:
    chiave = f"riga/{v.chiave}/{catena.value}/{indice}"
    osc = _oscillazione(chiave)
    prezzo_unita = _euro(v.prezzo * _fattore(v, catena) * (1 + D(osc) / 100))
    if v.peso_variabile:
        quantita = (v.quantita * (1 + D(_oscillazione(chiave + "/q")) * D("0.05"))).quantize(
            _GRAMMO
        )
    else:
        quantita = v.quantita
    prezzo = _euro(prezzo_unita * quantita)
    # Una riga scontata ogni tanto, mai nell'ultima spesa: è promo, fuori dal riferimento.
    sconto = (
        _euro(prezzo * D("0.25"))
        if v.promo and indice > 0 and zlib.crc32(chiave.encode()) % 4 == 0
        else D(0)
    )
    return RigaScontrino(
        id=id_demo(chiave),
        product_id=id_demo(f"prodotto/{v.chiave}"),
        testo_grezzo=v.testi[catena],
        quantita=quantita,
        prezzo=prezzo,
        sconto=sconto,
    )


def _scontrini(oggi: date) -> list[Scontrino]:
    righe: dict[tuple[Catena, int], list[RigaScontrino]] = {}
    for v in _tutte_le_voci():
        for catena, indice in _spese_della_voce(v):
            righe.setdefault((catena, indice), []).append(_riga(v, catena, indice))
    scontrini = []
    for catena, giorni in _GIORNI.items():
        for indice, giorni_fa in enumerate(giorni):
            del_viaggio = tuple(righe.get((catena, indice), ()))
            if not del_viaggio:
                continue
            chiave = f"scontrino/{catena.value}/{indice}"
            minuti = zlib.crc32(chiave.encode()) % 50 + 5
            scontrini.append(
                Scontrino(
                    id=id_demo(chiave),
                    catena=catena,
                    data_ora=datetime.combine(
                        oggi - timedelta(days=giorni_fa), time(_ORA[catena], minuti)
                    ),
                    totale=sum((r.prezzo - r.sconto for r in del_viaggio), D(0)),
                    righe=del_viaggio,
                )
            )
    return sorted(scontrini, key=lambda s: s.data_ora)


# --- Volantini della settimana ------------------------------------------------------------


def validita_dei_volantini(oggi: date) -> tuple[date, date]:
    """Da lunedì a domenica della settimana di `oggi`; da venerdì a domenica fino alla
    domenica della settimana dopo, così la demo resta valida almeno 3 giorni dopo il seed."""
    lunedi = oggi - timedelta(days=oggi.weekday())
    domenica = lunedi + timedelta(days=6)
    if oggi.weekday() >= 4:
        domenica += timedelta(days=7)
    return lunedi, domenica


def _offerta(
    catena: Catena,
    chiave: str,
    testo: str,
    prezzo_confezione: str,
    *,
    gruppo: str | None,
    confezione: tuple[str, UnitaBase] | None = None,
    barrato: str | None = None,
    sconto: int | None = None,
    condizione: CondizioneOfferta = CondizioneOfferta.NESSUNA,
    quantita_minima: int | None = None,
    prezzo_unitario: str | None = None,
    limite_pezzi: int | None = None,
) -> Offerta:
    """Un'offerta del volantino di `catena`. Su una confezione in kg o L il prezzo unitario è
    `prezzo_confezione / confezione`, salvo `prezzo_unitario` dato (multi-acquisto: quello
    effettivo a `quantita_minima`)."""
    confezione_quantita = None if confezione is None else D(confezione[0])
    confezione_unita = None if confezione is None else confezione[1]
    unita: UnitaBase | None = None
    unitario: Decimal | None = None
    if confezione_quantita is not None and confezione_unita is not UnitaBase.PEZZO:
        unita = confezione_unita
        unitario = (
            D(prezzo_unitario)
            if prezzo_unitario is not None
            else (D(prezzo_confezione) / confezione_quantita).quantize(D("0.0001"), ROUND_HALF_UP)
        )
    return Offerta(
        id=id_demo(f"offerta/{catena.value}/{chiave}"),
        chiave=chiave,
        testo_grezzo=testo,
        group_id=None if gruppo is None else id_demo(f"gruppo/{gruppo}"),
        # Abbinata per gruppo (ADR 0023): il testo del volantino non è un alias esatto di uno
        # scontrino, quindi nessun prodotto; gli attributi vengono dai prodotti del gruppo.
        product_id=None,
        prezzo_confezione=D(prezzo_confezione),
        prezzo_unitario=unitario,
        unita=unita,
        confezione_quantita=confezione_quantita,
        confezione_unita=confezione_unita,
        prezzo_barrato=None if barrato is None else D(barrato),
        sconto_dichiarato=None if sconto is None else D(sconto),
        condizione=condizione,
        quantita_minima=quantita_minima,
        limite_pezzi=limite_pezzi,
    )


KG, LT, PZ = UnitaBase.KG, UnitaBase.L, UnitaBase.PEZZO


# Le «conviene» sono 9 in tutto: la home ne mostra al più 10 (`OFFERTE_IN_HOME`), così sotto
# resta posto per una «storico insufficiente». Le offerte di contorno stanno nella norma.
# fmt: off
def _offerte_lidl() -> tuple[Offerta, ...]:
    o = _offerta
    return (
        # Nella norma: −4% sul prezzo pagato di solito.
        o(L, "latte", "Latte parzialmente scremato UHT 1 L", "1.05",
          gruppo="latte", confezione=("1", LT)),
        # Conviene (−34%) e scorta extra: gruppo non deperibile al livello 1.
        o(L, "pasta", "Spaghetti di semola 500 g", "0.59", gruppo="pasta",
          confezione=("0.5", KG), barrato="0.89", sconto=33),
        # Nella norma: banane a −3%.
        o(L, "banane", "Banane al kg", "1.45", gruppo="banane", confezione=("1", KG)),
        # Prezzo anomalo: un'offerta di un altro formato abbinata alla mozzarella (−84%).
        o(L, "mozzarella", "Mozzarella per pizza 1 kg", "0.99", gruppo="mozzarella",
          confezione=("1", KG)),
        # Storico insufficiente: ricotta comprata una volta sola.
        o(L, "ricotta", "Ricotta vaccina 250 g", "0.99", gruppo="ricotta",
          confezione=("0.25", KG), barrato="1.19", sconto=17),
        # Da verificare: attributi dei frollini non confermati, allergia alla frutta a guscio.
        o(L, "biscotti", "Biscotti frollini 350 g", "0.99", gruppo="biscotti",
          confezione=("0.35", KG), barrato="1.39", sconto=29),
        # Senza gruppo: resta in `/offerte` come non abbinata.
        o(L, "padella", "Padella antiaderente 28 cm", "9.99", gruppo=None),
        o(L, "riso", "Riso carnaroli 1 kg", "2.39", gruppo="riso", confezione=("1", KG)),
        o(L, "tonno", "Tonno all'olio di oliva 3x80 g", "2.59", gruppo="tonno",
          confezione=("0.24", KG), barrato="2.79", sconto=7),
        o(L, "mele", "Mele golden al kg", "1.89", gruppo="mele", confezione=("1", KG)),
        o(L, "insalata", "Insalata mista in busta", "0.89", gruppo="insalata",
          confezione=("1", PZ), barrato="0.99", sconto=10),
        o(L, "detersivo", "Detersivo per piatti al limone", "1.19", gruppo="detersivo",
          confezione=("1", PZ), barrato="1.29", sconto=8),
    )


def _offerte_eurospin() -> tuple[Offerta, ...]:
    o = _offerta
    return (
        # Conviene e il più basso tra le catene (contro Lidl a 1,05 €/L).
        o(E, "latte", "Latte parzialmente scremato UHT 1 L", "0.85", gruppo="latte",
          confezione=("1", LT), barrato="1.15", sconto=26),
        # Seconda catena: carne, caffè e olio sotto il prezzo Lidl, risparmio oltre i 5 €.
        o(E, "pollo", "Petto di pollo a fette 400 g", "2.76", gruppo="pollo",
          confezione=("0.4", KG), barrato="3.69", sconto=25),
        o(E, "macinato", "Macinato di bovino 500 g", "3.25", gruppo="macinato",
          confezione=("0.5", KG), barrato="4.59", sconto=29),
        o(E, "caffe", "Caffè macinato per moka 250 g", "2.24", gruppo="caffe",
          confezione=("0.25", KG), barrato="3.09", sconto=27),
        o(E, "olio", "Olio extravergine di oliva 1 L", "5.99", gruppo="olio",
          confezione=("1", LT), barrato="7.69", sconto=22),
        # Multi-acquisto su un gruppo in L: 2 confezioni a 1,45 € l'una, i 18 L della lista.
        # Sotto il 20% di sconto sul riferimento: niente scorta extra (rifiniture 10).
        o(E, "acqua", "Acqua naturale 6x1,5 L, prendine 2", "1.45", gruppo="acqua",
          confezione=("9", LT), condizione=CondizioneOfferta.MULTI_ACQUISTO,
          quantita_minima=2, prezzo_unitario="0.1611", barrato="1.79", sconto=19),
        # Storico insufficiente: cioccolato comprato una volta sola (da Coop).
        o(E, "cioccolato", "Tavoletta di cioccolato fondente 100 g", "0.99",
          gruppo="cioccolato", confezione=("1", PZ), barrato="1.39", sconto=29),
        o(E, "passata", "Passata di pomodoro 700 g", "0.75", gruppo="passata",
          confezione=("0.7", KG)),
        o(E, "riso", "Riso carnaroli 1 kg", "2.69", gruppo="riso", confezione=("1", KG)),
        o(E, "succo", "Succo di pesca 1 L", "1.15", gruppo="succo", confezione=("1", LT)),
        o(E, "zucchine", "Zucchine al kg", "1.89", gruppo="zucchine", confezione=("1", KG)),
        o(E, "piselli", "Piselli fini surgelati 450 g", "1.39", gruppo="piselli",
          confezione=("0.45", KG)),
    )


def _offerte_coop() -> tuple[Offerta, ...]:
    o = _offerta
    return (
        # Risparmio piccolo: lo yogurt costa meno che da Lidl, ma il viaggio non vale 5 €.
        o(C, "yogurt", "Yogurt bianco intero 4x125 g", "0.99", gruppo="yogurt",
          confezione=("1", PZ), barrato="1.49", sconto=34),
        # Serve la carta fedeltà Coop, che la demo non ha.
        o(C, "prosciutto", "Prosciutto cotto a fette 120 g, con carta", "0.99",
          gruppo="prosciutto", confezione=("0.12", KG),
          condizione=CondizioneOfferta.CARTA_FEDELTA, barrato="1.99", sconto=50),
        # Non conviene: più cara di quanto la paghi di solito.
        o(C, "passata", "Passata di pomodoro 700 g", "0.99", gruppo="passata",
          confezione=("0.7", KG)),
        o(C, "uova", "Uova medie x6", "2.29", gruppo="uova", confezione=("1", PZ)),
        # Multi-acquisto su un gruppo al pezzo: solo lo sconto dichiarato.
        o(C, "carta_igienica", "Carta igienica 8 rotoli, 2 confezioni", "2.49",
          gruppo="carta_igienica", confezione=("1", PZ),
          condizione=CondizioneOfferta.MULTI_ACQUISTO, quantita_minima=2, sconto=20),
        o(C, "latte", "Latte parzialmente scremato UHT 1 L", "1.29", gruppo="latte",
          confezione=("1", LT)),
        o(C, "caffe", "Caffè macinato per moka 250 g", "3.49", gruppo="caffe",
          confezione=("0.25", KG)),
        o(C, "arance", "Arance da tavola al kg", "1.79", gruppo="arance",
          confezione=("1", KG), barrato="1.99", sconto=10),
        o(C, "mele", "Mele golden al kg", "2.49", gruppo="mele", confezione=("1", KG)),
        o(C, "dentifricio", "Dentifricio al fluoro 75 ml", "1.39", gruppo="dentifricio",
          confezione=("1", PZ), barrato="1.49", sconto=7),
        o(C, "burro", "Burro 250 g", "2.49", gruppo="burro", confezione=("0.25", KG)),
    )

# fmt: on


def _volantini(oggi: date) -> list[Volantino]:
    da, a = validita_dei_volantini(oggi)
    volantini = []
    for catena, insegna, offerte in (
        (L, None, _offerte_lidl()),
        (E, None, _offerte_eurospin()),
        (C, INSEGNA_COOP, _offerte_coop()),
    ):
        chiave = f"volantino/{catena.value}/{da.isoformat()}"
        volantini.append(
            Volantino(
                id=id_demo(chiave),
                catena=catena,
                insegna=insegna,
                validita_da=da,
                validita_a=a,
                sha256=_sha256_di(chiave),
                offerte=offerte,
            )
        )
    return volantini


def _sha256_di(chiave: str) -> str:
    return hashlib.sha256(f"spesometro-demo/{chiave}".encode()).hexdigest()


# --- Scenario -----------------------------------------------------------------------------

PREFERENZE = Preferenze(
    catena_abituale=None,  # dedotta: Lidl, la catena con più giorni di spesa
    carte_fedelta=(Catena.LIDL,),
    insegna_coop=INSEGNA_COOP,
    risparmio_minimo_per_negozio=D(5),
    max_negozi=2,
    scorta_sconto_minimo=D("0.20"),
    scorta_budget=D(15),
)
ESCLUSIONI = (Esclusione(Attributo.FRUTTA_A_GUSCIO, TipoEsclusione.ALLERGIA),)


def scenario(oggi: date) -> Scenario:
    """Lo scenario della demo con lo storico che finisce a `oggi − 1` e i volantini della
    settimana di `oggi`."""
    voci = _tutte_le_voci()
    return Scenario(
        oggi=oggi,
        gruppi=tuple(_gruppo(v) for v in voci),
        prodotti=tuple(_prodotto(v) for v in voci),
        alias=tuple(a for v in voci for a in _alias(v)),
        scontrini=tuple(_scontrini(oggi)),
        volantini=tuple(_volantini(oggi)),
        preferenze=PREFERENZE,
        esclusioni=ESCLUSIONI,
    )
