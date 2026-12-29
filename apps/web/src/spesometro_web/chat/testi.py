"""Testi della pagina `/chat`: costanti e funzioni pure, senza NiceGUI né database."""

from collections.abc import Mapping, Sequence
from typing import Any

from spesometro_core.chat import LUNGHEZZA_MASSIMA_DOMANDA, fonti_da_json, riga_fonti
from spesometro_core.guardrail import DOMANDE_MINUTO

TITOLO = "Chat"
TESTO_NON_CONFIGURATA = "Chat non configurata: manca la chiave del servizio."
TESTO_NON_DISPONIBILE = "La chat non si può leggere ora: riprova tra poco."
TESTO_SEGNAPOSTO = "Chiedi dei tuoi acquisti, delle offerte o del magazzino"
TESTO_CHIEDI = "Chiedi"
TESTO_NUOVA_CONVERSAZIONE = "Nuova conversazione"
TESTO_STO_CERCANDO = "Sto cercando…"
TESTO_CONVERSAZIONE_VUOTA = "Nessuna domanda ancora. Qualche esempio:"
TESTO_NON_SALVATA = "Non riesco a rispondere adesso, riprova tra poco."
TESTO_NON_ARCHIVIATA = "Non riesco ad aprire una nuova conversazione adesso: riprova tra poco."
TESTO_TROPPO_LUNGA = f"La domanda può avere al massimo {LUNGHEZZA_MASSIMA_DOMANDA} caratteri."
TESTO_TROPPE_AL_MINUTO = (
    f"Al massimo {DOMANDE_MINUTO} domande al minuto: aspetta un momento e riprova."
)
TESTO_GIA_IN_CORSO = "Sto ancora rispondendo alla domanda di prima: aspetta che finisca."
TESTO_SOLA_LETTURA = (
    "La chat legge i tuoi dati ma non cambia lista, magazzino o preferenze: per quello usa le "
    "pagine."
)

DOMANDE_DI_ESEMPIO = (
    "Cosa mi sta finendo?",
    "Cosa c'è in offerta questa settimana?",
    "Quanto ho speso di caffè negli ultimi 3 mesi?",
)


def riga_delle_fonti(fonti: Sequence[Mapping[str, Any]] | None) -> str:
    """La riga «Fonti: …» di una risposta salvata (`chat_message.fonti`)."""
    return riga_fonti(fonti_da_json(fonti))
