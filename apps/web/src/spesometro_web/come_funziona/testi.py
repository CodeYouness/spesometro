"""Testi della pagina «Come funziona» (rifiniture 06). Nessun dato dell'utente."""

from dataclasses import dataclass

from spesometro_core.guardrail import (
    CARICAMENTI_ORA,
    DOMANDE_GIORNO,
    QUOTA_DEMO_DOMANDE,
    QUOTA_DEMO_JOB,
    Limiti,
)

from spesometro_web.limiti_file import in_mb
from spesometro_web.salvataggio.caricamento import DIMENSIONE_MASSIMA_BYTE
from spesometro_web.volantini.caricamento import CARICAMENTO_MASSIMO_BYTE, PDF_MASSIMO_BYTE

TITOLO = "Come funziona"
INTRO = (
    "Il modello serve per il linguaggio: leggere uno scontrino, capire che «LATTE PS UHT» è "
    "il tuo latte, rispondere a una domanda. Le decisioni le prende il codice, con regole che "
    "si possono controllare; ogni numero porta una confidenza e una fonte, e dove conta decidi tu."
)


@dataclass(frozen=True, slots=True)
class Passo:
    nome: str
    chi: str  # «modello», «codice» o «tu»
    cosa: str


@dataclass(frozen=True, slots=True)
class ModelliInUso:
    """I modelli configurati (`VISION_PROVIDER`, `TEXT_PROVIDER`, `CHAT_PROVIDER`): la pagina li
    nomina così come sono, mai scritti fissi (code review, 9/12). `None`: non noto o assente."""

    visione: str | None = None
    testo: str | None = None
    chat: str | None = None


def _modello(generico: str, nome: str | None) -> str:
    return f"{generico} ({nome})" if nome else generico


def pipeline(modelli: ModelliInUso = ModelliInUso()) -> tuple[Passo, ...]:
    visione = _modello("il modello di visione", modelli.visione)
    return (
        Passo(
            "Scontrino",
            "modello",
            f"La foto, ridotta e senza metadati, va al {visione.removeprefix('il ')}, che "
            "restituisce un JSON con uno schema fisso (nessun campo di pagamento). Se la somma "
            "delle righe non torna col totale, il modello riprova con la discrepanza. Il testo "
            "passa dalla redazione prima di essere salvato.",
        ),
        Passo("Conferma", "tu", "Controlli la bozza, correggi e confermi: prima nulla è salvato."),
        Passo(
            "Abbinamento",
            "codice + modello",
            "Ogni riga cerca il tuo prodotto: prima gli alias già confermati, poi la somiglianza "
            "dei trigrammi in Postgres, solo alla fine "
            f"{_modello('il modello di testo', modelli.testo)}. Sotto soglia di confidenza la "
            "riga va in revisione e la decidi tu.",
        ),
        Passo(
            "Magazzino",
            "codice",
            "Dai tuoi acquisti stima quanto ti resta e quando finisce, con un livello di "
            "confidenza; «È finito» e «Ne ho ancora» la correggono. Ricalcolo ogni notte.",
        ),
        Passo(
            "Offerte",
            "modello + codice",
            f"Le pagine dei volantini le legge {visione}; il verdetto lo dà il codice, contro il "
            "prezzo che paghi tu di solito (dagli scontrini, mai dalla media dei volantini).",
        ),
        Passo(
            "Lista",
            "codice + tu",
            "Il grafo qui sotto: stima il fabbisogno, sceglie le catene solo se il viaggio "
            "conviene, si ferma e aspetta che tu approvi, modifichi o scarti.",
        ),
        Passo(
            "Chat",
            "modello",
            f"{_modello('Il modello della chat', modelli.chat)} risponde usando strumenti in "
            "sola lettura sui tuoi dati, con le fonti sotto ogni risposta. Non scrive nulla.",
        ),
    )


TITOLO_GRAFO = "Il grafo della lista"
NOTA_GRAFO = (
    "Generato dal grafo LangGraph che gira nell'app. Tratteggiato: lo fa la macchina. In blu: "
    "«approvazione», dove il grafo si ferma (interrupt) e lo stato resta salvato in Postgres "
    "finché non rispondi. Le frecce tratteggiate sono le tue tre risposte."
)


def _dollari(valore: object) -> str:
    return f"{valore:.2f}".replace(".", ",")


TITOLO_GUARDRAIL = "Guardrail"


def guardrail(limiti: Limiti) -> tuple[str, ...]:
    return (
        f"Tetto di spesa: {_dollari(limiti.tetto_utente_usd)} $ al giorno per utente, contando "
        f"anche i lavori in coda. Oltre {_dollari(limiti.allarme_globale_usd)} $ spesi da tutti "
        "nello stesso giorno, l'app non chiama modelli fino a domani e i lavori in coda "
        "aspettano.",
        f"Ogni giorno: {limiti.pagine_giorno} pagine di volantino, {limiti.scontrini_giorno} "
        f"scontrini e {DOMANDE_GIORNO} domande in chat; al massimo {CARICAMENTI_ORA} caricamenti "
        f"all'ora. L'account demo ha {QUOTA_DEMO_JOB} lavori e {QUOTA_DEMO_DOMANDE} domande al "
        "giorno.",
        *_ALTRI_GUARDRAIL,
    )


_ALTRI_GUARDRAIL = (
    f"Un caricamento pesa al massimo {in_mb(CARICAMENTO_MASSIMO_BYTE)} in tutto: "
    f"{in_mb(DIMENSIONE_MASSIMA_BYTE)} per foto, {in_mb(PDF_MASSIMO_BYTE)} per un PDF.",
    "Lo schema dell'estrazione non chiede dati di pagamento; codici fiscali e numeri di carta "
    "letti per sbaglio sono cancellati prima di salvare o tracciare.",
    "Le tracce delle chiamate ai modelli non contengono input né output.",
    "Ogni lavoro mostra modello, tempo e costo; ogni dato non rivisto è tratteggiato.",
    "Nessun modello uscito da meno di 30 giorni va in produzione: prima passa dalla valutazione.",
)
