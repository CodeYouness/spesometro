"""Testi di `/collega` e `/collegamenti`."""

from datetime import datetime
from urllib.parse import urlsplit

from spesometro_core.scontrino import FUSO_DEGLI_SCONTRINI

TITOLO_CONSENSO = "Collega un assistente"
TITOLO_COLLEGAMENTI = "Assistenti collegati"
INTRO_COLLEGAMENTI = (
    "Puoi fare a Claude le domande sulla tua spesa: cosa è in offerta, dove costa meno, cosa sta "
    "finendo. Il modello è quello del tuo account."
)
PASSI = (
    "In Claude apri Impostazioni, poi Connettori.",
    "Aggiungi un connettore personalizzato e incolla l'indirizzo qui sopra.",
    "Premi Collega, entra con il tuo account Spesometro e autorizza.",
)
PUO_FARE = (
    "leggere acquisti, prezzi pagati, offerte dei tuoi volantini, scorte stimate e lista",
    "creare bozze di scontrini, che poi confermi tu nell'app",
)
NON_PUO_FARE = "Non può confermare scontrini, cambiare la lista o vedere la tua password."
AVVISO_TUO = "Continua solo se hai iniziato tu questo collegamento, adesso."
AVVISO_LOCALE = (
    "La risposta torna a un programma su questo computer. Autorizza solo se lo hai appena avviato."
)
AVVISO_DATI = (
    "I dati che l'assistente legge arrivano a chi lo fornisce (per esempio Anthropic o OpenAI) e "
    "seguono le sue regole."
)
AVVISO_DURATA = (
    "Un collegamento dura al massimo 180 giorni, poi va rifatto dall'assistente. Se lo rifai "
    "prima, i 180 giorni ripartono."
)
AVVISO_PREZZI = (
    "Le offerte sono lette dai volantini da un modello e possono contenere errori: fanno fede il "
    "volantino ufficiale e il cartellino. Spesometro non è affiliato alle catene."
)
RICHIESTA_SCADUTA = (
    "Questa richiesta è scaduta o già usata. Torna nell'assistente e ricomincia il collegamento."
)
DEMO_ESCLUSA = "L'account demo non si può collegare a un assistente."
NON_ATTIVO = "Il collegamento con gli assistenti non è attivo."
NON_DISPONIBILE = "I collegamenti non si possono leggere ora: riprova tra poco."
NESSUN_COLLEGAMENTO = "Nessun assistente collegato."


def testo_chi(email: str, nome_client: str) -> str:
    return f"«{nome_client}» (nome dichiarato dall'assistente) chiede i dati di {email}."


def testo_destinazione(ritorno: str) -> str:
    return f"Dopo l'autorizzazione torni su {urlsplit(ritorno).hostname}."


def _giorno(istante: datetime) -> str:
    return istante.astimezone(FUSO_DEGLI_SCONTRINI).strftime("%d/%m/%Y")


def testo_uso(creato_il: datetime, ultimo_uso_il: datetime | None, chiamate: int) -> str:
    dal = f"dal {_giorno(creato_il)}"
    if ultimo_uso_il is None:
        return f"{dal} · mai usato"
    volte = "1 richiesta" if chiamate == 1 else f"{chiamate} richieste"
    return f"{dal} · {volte} · ultima il {_giorno(ultimo_uso_il)}"
