"""Testi e validazione della pagina `/preferenze`: funzioni pure, senza NiceGUI né database."""

from decimal import Decimal, InvalidOperation

from spesometro_core import Attributo, Catena, TipoEsclusione
from spesometro_core.lista import NOMI_CATENA, ORDINE_CATENE, CatenaAbituale
from spesometro_db.lista import Preferenze

TESTO_NON_DISPONIBILE = "Le preferenze non si possono leggere ora: riprova tra poco."
TESTO_NON_SALVATE = "Preferenze non salvate: riprova tra poco."
TESTO_SALVATE = "Preferenze salvate"
TESTO_DEDOTTA = "Dedotta dagli scontrini"
TESTO_NESSUNA_ESCLUSIONE = "Nessuna esclusione"
TESTO_TIPI_ESCLUSIONE = (
    "Allergia: fuori le offerte con l'attributo e quelle con attributi non verificati. "
    "Dieta: fuori solo le offerte con l'attributo."
)

MAX_NEGOZI = (1, 2, 3)
# `Numeric(8, 2)` di soglia e budget.
_EURO_MASSIMO = Decimal("999999.99")

NOMI_ATTRIBUTO = {
    Attributo.MAIALE: "Maiale",
    Attributo.CARNE: "Carne",
    Attributo.PESCE: "Pesce",
    Attributo.ALCOL: "Alcol",
    Attributo.GLUTINE: "Glutine",
    Attributo.LATTOSIO: "Lattosio",
    Attributo.FRUTTA_A_GUSCIO: "Frutta a guscio",
}
NOMI_TIPO = {TipoEsclusione.ALLERGIA: "allergia", TipoEsclusione.DIETA: "dieta"}


def nome_catena(catena: Catena) -> str:
    nome = NOMI_CATENA[catena]
    return nome[0].upper() + nome[1:]


def opzioni_catena_abituale(dedotta: CatenaAbituale | None) -> dict[str, str]:
    """Le scelte della catena abituale: `""` è «dedotta dagli scontrini», con quella dedotta."""
    nessuna = (
        TESTO_DEDOTTA if dedotta is None else f"{TESTO_DEDOTTA} ({nome_catena(dedotta.catena)})"
    )
    return {"": nessuna} | {c.value: nome_catena(c) for c in ORDINE_CATENE}


def opzioni_carte() -> dict[str, str]:
    """Le carte fedeltà: solo le catene vere, non «altro negozio»."""
    return {c.value: nome_catena(c) for c in ORDINE_CATENE if c is not Catena.ALTRA}


def testo_dedotta(dedotta: CatenaAbituale | None) -> str:
    if dedotta is None:
        return "Nessuno scontrino ancora: la catena abituale non si può dedurre."
    return (
        f"Dagli scontrini: {nome_catena(dedotta.catena)}, dove fai più spesa negli ultimi 90 "
        "giorni. Vale se non ne scegli una."
    )


def testo_esclusione(attributo: Attributo, tipo: TipoEsclusione) -> str:
    return f"{NOMI_ATTRIBUTO[attributo]} · {NOMI_TIPO[tipo]}"


def numero_campo(valore: Decimal) -> str:
    """Per un campo di testo: con la virgola, senza zeri inutili (5.00 → 5; 2.50 → 2,5)."""
    if valore == valore.to_integral_value():
        return str(valore.quantize(Decimal(1)))
    return str(valore.normalize()).replace(".", ",")


def percentuale_campo(frazione: Decimal) -> str:
    """0.20 → «20»."""
    return numero_campo(frazione * 100)


def _decimale(testo: str) -> Decimal | None:
    pulito = testo.replace("€", "").replace("%", "").strip().replace(",", ".")
    try:
        valore = Decimal(pulito)
    except InvalidOperation:
        return None
    return valore if valore.is_finite() else None


def _euro(testo: str, nome: str, errori: list[str]) -> Decimal:
    valore = _decimale(testo)
    if valore is None or valore < 0 or valore > _EURO_MASSIMO or valore != round(valore, 2):
        errori.append(f"{nome}: un importo in euro da 0 in su, al massimo coi centesimi.")
        return Decimal(0)
    return valore


def _negozi(valore: object) -> int | None:
    """Dal select arriva un `int`; da un campo di testo una stringa. `bool` non vale."""
    if isinstance(valore, str) and valore.strip().isdigit():
        valore = int(valore)
    if isinstance(valore, int) and not isinstance(valore, bool) and valore in MAX_NEGOZI:
        return valore
    return None


def valida(
    *,
    catena_abituale: str | None,
    carte_fedelta: list[str] | None,
    soglia: str,
    max_negozi: object,
    sconto_percento: str,
    budget: str,
) -> tuple[Preferenze | None, list[str]]:
    """Le preferenze dai campi della pagina, o gli errori (in italiano) se un valore non va.

    Catena `""` o `None` = dedotta; soglia e budget in euro ≥ 0 coi centesimi; negozi da 1 a 3;
    sconto minimo in percentuale intera tra 1 e 99 (nel database la frazione, 0 < x < 1). Le
    esclusioni si salvano a parte: qui restano vuote.
    """
    errori: list[str] = []
    catena: Catena | None = None
    if catena_abituale:
        try:
            catena = Catena(catena_abituale)
        except ValueError:
            errori.append("Catena abituale: scegline una dall'elenco.")
    carte: set[Catena] = set()
    for c in carte_fedelta or []:
        try:
            carte.add(Catena(c))
        except ValueError:
            errori.append("Carte fedeltà: scegli dall'elenco.")
            break
    risparmio = _euro(soglia, "Soglia di viaggio", errori)
    negozi = _negozi(max_negozi)
    if negozi is None:
        errori.append("Numero massimo di negozi: 1, 2 o 3.")
    percento = _decimale(sconto_percento)
    if percento is None or percento != percento.to_integral_value() or not 1 <= percento <= 99:
        errori.append("Sconto minimo della scorta extra: una percentuale intera tra 1 e 99.")
    tetto = _euro(budget, "Budget della scorta extra", errori)
    if errori or negozi is None or percento is None:
        return None, errori
    return (
        Preferenze(
            catena_abituale=catena,
            carte_fedelta=tuple(c for c in ORDINE_CATENE if c in carte),
            risparmio_minimo_per_negozio=risparmio,
            max_negozi=negozi,
            scorta_sconto_minimo=percento / 100,
            scorta_budget=tetto,
        ),
        [],
    )
