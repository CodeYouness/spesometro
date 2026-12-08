"""Testi della home (DESIGN.md, «Home»): funzioni pure, testate senza NiceGUI.

La frase d'apertura riassume «le offerte che ti riguardano» (SPEC §2.3) come la direbbe un
cassiere: quante sono e qual è la migliore. La riga sopra dice il giorno e la settimana.
"""

from collections.abc import Iterable
from datetime import date

from spesometro_core.verdetto import Etichetta
from spesometro_db.verdetti import OffertaConVerdetto

from spesometro_web.stile.verdetto import percentuale
from spesometro_web.volantini.testi import nome_catena

GIORNI = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
MESI = (
    "gennaio",
    "febbraio",
    "marzo",
    "aprile",
    "maggio",
    "giugno",
    "luglio",
    "agosto",
    "settembre",
    "ottobre",
    "novembre",
    "dicembre",
)
TESTO_NESSUNA_OFFERTA = "Nessuna offerta su ciò che compri questa settimana."


def riga_del_giorno(oggi: date, catene: Iterable[str] = ()) -> str:
    """«Martedì 8 dicembre · settimana 50 · Coop, Lidl» (settimana ISO; poi le catene delle
    offerte in vetrina, in ordine alfabetico)."""
    giorno = f"{GIORNI[oggi.weekday()]} {oggi.day} {MESI[oggi.month - 1]}"
    riga = f"{giorno[0].upper()}{giorno[1:]} · settimana {oggi.isocalendar().week}"
    nomi = sorted({nome_catena(c) for c in catene})
    return f"{riga} · {', '.join(nomi)}" if nomi else riga


def nome_breve(con_verdetto: OffertaConVerdetto) -> str:
    """Il nome del gruppo in minuscolo (il bisogno: «pasta di semola»), o il testo dell'offerta."""
    offerta = con_verdetto.offerta
    nome = offerta.nome_gruppo or offerta.testo_grezzo
    if not nome or nome[1:2].isupper():  # «UHT…»: le sigle restano maiuscole
        return nome
    return nome[0].lower() + nome[1:]


def conviene(con_verdetto: OffertaConVerdetto) -> bool:
    verdetto = con_verdetto.verdetto
    return verdetto is not None and verdetto.etichetta is Etichetta.CONVIENE


def frase_apertura(offerte: list[OffertaConVerdetto]) -> str:
    """«9 offerte su ciò che compri questa settimana. La migliore: pasta di semola, −33%.»

    `offerte` è la selezione della home (`offerte_per_la_home`): prima le «conviene» dal risparmio
    maggiore, quindi la migliore è la prima «conviene».
    """
    if not offerte:
        return TESTO_NESSUNA_OFFERTA
    quante = "1 offerta" if len(offerte) == 1 else f"{len(offerte)} offerte"
    frase = f"{quante} su ciò che compri questa settimana."
    migliore = next((o for o in offerte if conviene(o)), None)
    if migliore is None or migliore.verdetto is None or migliore.verdetto.scarto is None:
        return frase
    return f"{frase} La migliore: {nome_breve(migliore)}, {percentuale(migliore.verdetto.scarto)}."
