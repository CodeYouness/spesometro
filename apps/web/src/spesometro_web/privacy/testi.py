"""Testi della pagina `/privacy` (SPEC §4.4, spec guardrail S4): nessun dato personale qui.

Titolare e contatto arrivano da `PRIVACY_TITOLARE` e `PRIVACY_CONTATTO`; senza, «da configurare».
I link ai DPA dei sub-processor sono stati verificati il 7/12/2026.
"""

from dataclasses import dataclass

PERCORSO_PRIVACY = "/privacy"
DA_CONFIGURARE = "da configurare"

TITOLO = "Privacy"
INTRO = (
    "Spesometro è un progetto personale, non commerciale, che aiuta a gestire la spesa di casa: "
    "legge scontrini e volantini, stima cosa sta finendo e propone una lista. Qui trovi chi "
    "tratta i tuoi dati, per cosa, per quanto tempo e con quali fornitori."
)


# ADR 0036: il riuso della lettura dei volantini tra account.
TESTO_RIUSO_VOLANTINI = (
    "Le offerte lette da un volantino possono essere riusate per un altro account che carica "
    "lo stesso identico file; nessun altro dato passa tra account."
)

# ADR 0038: il connettore per gli assistenti dell'utente.
TESTO_ASSISTENTI = (
    "Se colleghi un assistente (per esempio Claude), i dati che gli fai leggere arrivano al suo "
    "fornitore, scelto da te, con le regole del tuo account da lui. Conserviamo nome "
    "dell'assistente, data del collegamento, ultimo uso e numero di richieste, mai le domande. "
    "Puoi scollegarlo quando vuoi da «Assistenti collegati»."
)


@dataclass(frozen=True, slots=True)
class Sezione:
    titolo: str
    paragrafi: tuple[str, ...]


SEZIONI = (
    Sezione(
        "Finalità e base giuridica",
        (
            "I dati servono solo a gestire la tua spesa domestica dentro l'app: estrarre le righe "
            "degli scontrini e le offerte dei volantini, abbinarle ai tuoi prodotti, stimare il "
            "magazzino, preparare la lista e rispondere alle domande che fai alla chat sui tuoi "
            "dati. Base giuridica: esecuzione del servizio che hai "
            "chiesto (art. 6(1)(b) GDPR).",
        ),
    ),
    Sezione(
        "Dati trattati",
        (
            "Foto e screenshot degli scontrini, PDF e immagini dei volantini; le righe e le "
            "offerte estratte; catalogo, magazzino, liste e preferenze (catene, carte fedeltà, "
            "allergie e diete che scegli di indicare); le domande e le risposte della chat; "
            "l'account (email e identificativo).",
            TESTO_RIUSO_VOLANTINI,
            TESTO_ASSISTENTI,
        ),
    ),
    Sezione(
        "Minimizzazione",
        (
            "Le immagini sono ridotte e ripulite dai metadati (posizione, dispositivo) prima "
            "dell'invio ai modelli, ma l'immagine intera, ridotta, arriva al fornitore del "
            "modello: anche la zona del pagamento, se è nella foto. Lo schema di estrazione non "
            "ha campi di pagamento e il testo estratto passa da una redazione automatica (codici "
            "fiscali, numeri di carta) prima di essere salvato o tracciato.",
        ),
    ),
    Sezione(
        "Conservazione",
        (
            "Gli originali caricati restano al massimo 7 giorni e sono eliminati quando confermi "
            "lo scontrino o il volantino; fa eccezione una pagina di volantino ancora in coda per "
            "la lettura, eliminata appena letta. Le righe estratte, i messaggi della chat (anche "
            "delle conversazioni chiuse con «Nuova conversazione») e gli altri dati restano finché "
            "l'account esiste. Le sessioni di accesso (account, email e ora) si cancellano quando "
            "esci, o dopo 30 giorni. Un backup settimanale cifrato del database è conservato per "
            "30 giorni.",
        ),
    ),
    Sezione(
        "I tuoi diritti",
        (
            "Puoi chiedere accesso, rettifica, cancellazione completa (account, dati e file), "
            "portabilità dei dati e opposizione scrivendo al contatto qui sopra. Puoi anche "
            "proporre reclamo al Garante per la protezione dei dati personali "
            "(www.garanteprivacy.it).",
        ),
    ),
    Sezione(
        "Account demo",
        (
            "L'account demo contiene uno storico sintetico generato da script: nessun dato "
            "reale di persone. Gli unici contenuti veri sono volantini pubblici delle catene.",
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class SubProcessor:
    nome: str
    ruolo: str
    sede: str
    dpa: str


TITOLO_SUB_PROCESSOR = "Fornitori (sub-processor)"
NOTA_TRASFERIMENTI = (
    "I trasferimenti fuori dall'UE avvengono con le clausole contrattuali standard (SCC) previste "
    "dai DPA dei fornitori."
)
SUB_PROCESSOR = (
    SubProcessor(
        "Supabase",
        "Database, autenticazione, archivio dei file",
        "UE (Francoforte)",
        "https://supabase.com/legal/dpa",
    ),
    SubProcessor(
        "Railway",
        "Hosting dell'app",
        "UE (Amsterdam) / USA",
        "https://railway.com/legal/dpa",
    ),
    SubProcessor(
        "Anthropic",
        "Modelli per l'estrazione, l'abbinamento e la chat sui dati",
        "USA (SCC)",
        "https://www.anthropic.com/legal/data-processing-addendum",
    ),
    SubProcessor(
        "Mistral AI",
        "Ricerca nei volantini (embedding); modelli alternativi per estrazione, abbinamento e chat",
        "UE (Svezia)",
        "https://legal.mistral.ai/terms/data-processing-addendum",
    ),
    SubProcessor(
        "OpenRouter",
        "Solo valutazione dei modelli (6/12): scontrini del titolare e volantini pubblici, "
        "nessun dato degli utenti",
        "USA (SCC)",
        "https://openrouter.ai/data-processing-agreement",
    ),
    SubProcessor(
        "LangSmith (LangChain)",
        "Tracce delle chiamate ai modelli, con input e output nascosti",
        "UE",
        "https://www.langchain.com/standard-dpa",
    ),
    SubProcessor(
        "Cloudflare R2",
        "Backup settimanale cifrato",
        "UE",
        "https://www.cloudflare.com/cloudflare-customer-dpa/",
    ),
)


def testo_titolare(titolare: str | None) -> str:
    return f"Titolare del trattamento: {titolare or DA_CONFIGURARE}"


def testo_contatto(contatto: str | None) -> str:
    return f"Contatto: {contatto or DA_CONFIGURARE}"
