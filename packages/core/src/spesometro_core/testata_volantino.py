"""Testata del volantino: proposta del modello sulla prima pagina e conferma dell'utente.

Spec del salvataggio dei volantini («Preparazione e testata»), ADR 0023. La testata proposta
vive nel `risultato` del `Job` di preparazione; il `Flyer` nasce solo dalla conferma, che passa
da `leggi_conferma`. Nessun database; il `Provider` arriva da fuori.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from spesometro_core.enumerazioni import Catena, TipoVolantino

# Catene del perimetro (SPEC §1): `altra` è respinta alla conferma.
CATENE_AMMESSE = (Catena.LIDL, Catena.EUROSPIN, Catena.COOP)
# Insegna Coop di riferimento (SPEC appendice B punto 5, ADR 0023).
INSEGNA_COOP_RIFERIMENTO = "Coop Alleanza 3.0"
# Costo medio di una pagina con `volantino-v2` su Haiku 5.5 (report dell'eval del 2/12).
COSTO_MEDIO_PAGINA_USD = Decimal("0.012")
# Tetto di pagine per volantino: oltre, il volantino è respinto (nessun troncamento).
PAGINE_MASSIME = 60

MESSAGGIO_CATENA_MANCANTE = "Scegli la catena del volantino."
MESSAGGIO_CATENA_FUORI = "Solo i volantini di Lidl, Eurospin e Coop si possono salvare."
MESSAGGIO_VALIDITA_MANCANTE = "Servono le date di inizio e fine validità."
MESSAGGIO_VALIDITA_INVERTITA = "La fine della validità non può precedere l'inizio."


def costo_stimato(pagine: int) -> Decimal:
    """Pagine × costo medio a pagina, in USD."""
    return COSTO_MEDIO_PAGINA_USD * pagine


def _stessa_insegna(a: str, b: str) -> bool:
    return "".join(a.casefold().split()) == "".join(b.casefold().split())


def incluso_proposto(catena: Catena | None, insegna: str | None) -> bool:
    """Il valore di `incluso` proposto alla conferma: falso solo per un volantino Coop di
    un'insegna diversa da quella di riferimento (spazi e maiuscole non contano). Una Coop
    senza insegna resta inclusa: l'utente la vede e decide."""
    if catena is not Catena.COOP or not insegna:
        return True
    return _stessa_insegna(insegna, INSEGNA_COOP_RIFERIMENTO)


@dataclass(frozen=True, slots=True)
class TestataConfermata:
    """La testata che l'utente conferma: ciò che il `Flyer` riceve (più impronta e pagine)."""

    __test__ = False  # per pytest: il nome comincia con «Test» ma non è una classe di test

    catena: Catena
    insegna: str | None
    validita_da: date
    validita_a: date
    tipo: TipoVolantino
    incluso: bool
    url_origine: str | None


def _data(valore: str) -> date | None:
    try:
        return date.fromisoformat(valore.strip())
    except ValueError:
        return None


def leggi_conferma(
    *,
    catena: str,
    insegna: str,
    validita_da: str,
    validita_a: str,
    tipo: str,
    incluso: bool,
    url_origine: str,
) -> TestataConfermata | str:
    """I campi del modulo di conferma (input svuotati = `''`, NiceGUI 4.0) → la testata, oppure
    il messaggio del primo errore. Catena del perimetro, validità presenti e ordinate; `tipo`
    vuoto vale `settimanale`."""
    if not catena:
        return MESSAGGIO_CATENA_MANCANTE
    try:
        scelta = Catena(catena)
    except ValueError:
        return MESSAGGIO_CATENA_FUORI
    if scelta not in CATENE_AMMESSE:
        return MESSAGGIO_CATENA_FUORI
    da, a = _data(validita_da), _data(validita_a)
    if da is None or a is None:
        return MESSAGGIO_VALIDITA_MANCANTE
    if a < da:
        return MESSAGGIO_VALIDITA_INVERTITA
    return TestataConfermata(
        catena=scelta,
        insegna=insegna.strip() or None,
        validita_da=da,
        validita_a=a,
        tipo=TipoVolantino(tipo) if tipo else TipoVolantino.SETTIMANALE,
        incluso=incluso,
        url_origine=url_origine.strip() or None,
    )
