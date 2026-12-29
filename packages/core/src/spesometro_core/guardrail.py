"""Guardrail come regole pure (SPEC §4.2, §4.3; spec guardrail S4; ADR 0030).

Prima di ogni azione dell'utente che accoda lavoro per i modelli l'app legge il consumo (dalla
tabella `job` e dai messaggi della chat, in `spesometro_db.guardrail`) e chiede qui se l'azione
è ammessa. Ordine dei controlli: conto attivo → allarme globale → tetto utente → quota del
giorno (demo o utente) → bozze e preparazioni aperte → caricamenti all'ora. Nessuna query e
nessun orologio: l'istante lo passa chi chiama.

Due grandezze diverse (S5-12): il **pagato** di oggi e il **previsto** dei lavori ancora in coda.
L'allarme globale guarda solo il pagato, così a mezzanotte rientra da solo anche con una coda
lunga; il tetto dell'utente guarda la somma.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from spesometro_core.scontrino import FUSO_DEGLI_SCONTRINI
from spesometro_core.testata_volantino import COSTO_MEDIO_PAGINA_USD, costo_stimato

VARIABILE_TETTO_UTENTE = "TETTO_UTENTE_USD"
VARIABILE_ALLARME_GLOBALE = "ALLARME_GLOBALE_USD"
VARIABILE_QUOTA_PAGINE = "QUOTA_PAGINE_GIORNO"
VARIABILE_QUOTA_SCONTRINI = "QUOTA_SCONTRINI_GIORNO"
VARIABILE_QUOTA_PAGINE_CATALOGO = "QUOTA_PAGINE_CATALOGO"


@dataclass(frozen=True, slots=True)
class Limiti:
    """I limiti che si cambiano da variabili d'ambiente, senza deploy del codice (ADR 0030,
    precisazione del 29/12). Un valore che non è positivo, o un tetto dell'utente sopra
    l'allarme di tutti, è un errore di configurazione."""

    tetto_utente_usd: Decimal = Decimal("1.00")
    allarme_globale_usd: Decimal = Decimal("5.00")
    pagine_giorno: int = 180  # tre volantini da 60 pagine nello stesso giorno
    scontrini_giorno: int = 15
    pagine_catalogo: int = 180  # l'account del catalogo comune (ADR 0039) ha la sua quota

    def __post_init__(self) -> None:
        for nome in self.__dataclass_fields__:
            if getattr(self, nome) <= 0:
                raise ValueError(f"{nome} deve essere maggiore di zero")
        if self.tetto_utente_usd > self.allarme_globale_usd:
            raise ValueError("il tetto dell'utente non può superare l'allarme globale")


LIMITI_DEFAULT = Limiti()

# Limiti fissi.
QUOTA_DEMO_JOB = 30
QUOTA_DEMO_DOMANDE = 40  # domande in chat al giorno, separate dai `Job` (ADR 0031)
DOMANDE_GIORNO = 60  # domande in chat al giorno per gli utenti non demo
DOMANDE_MINUTO = 6
FINESTRA_DOMANDE = timedelta(minutes=1)
CARICAMENTI_ORA = 10
FINESTRA_CARICAMENTI = timedelta(minutes=60)
BOZZE_APERTE_MASSIME = 10
PREPARAZIONI_APERTE_MASSIME = 3
RIGHE_MASSIME_SCONTRINO = 150  # righe più sconti: uno scontrino vero molto lungo sta sotto 100

# Il conto è bloccato o non c'è più: lo stesso testo ovunque, senza dire quale dei due.
MESSAGGIO_SESSIONE_NON_VALIDA = "La tua sessione non è più valida: accedi di nuovo."

# Il «giorno» dei tetti e della quota: giorno di calendario in Italia, come gli scontrini.
FUSO_DEI_LIMITI = FUSO_DEGLI_SCONTRINI

# I tipi di `Job` che chiamano un `Provider` o l'`Incorporatore` degli embedding (fonte unica).
# Il ricalcolo del magazzino e il grafo della lista non chiamano modelli e non contano.
TIPI_JOB_LLM = frozenset(
    {
        "estrazione_scontrino",
        "matching_scontrino",
        "preparazione_volantino",
        "estrazione_pagina_volantino",
        "matching_volantino",
        "matching_offerte_valide",
        "embedding_offerte",
    }
)
# Un caricamento è il `Job` che nasce da un file dell'utente: scontrino o volantino.
TIPI_CARICAMENTO = frozenset({"estrazione_scontrino", "preparazione_volantino"})
# La quota demo conta solo i lavori dei caricamenti (rifiniture 02, ADR 0030 precisazione 9/12):
# scontrino, preparazione e pagine del volantino. Matching, embedding e ricalcolo non consumano
# la quota (nascono da sé o da una conferma) ma restano sotto i tetti di spesa.
TIPI_JOB_QUOTA = frozenset(
    {"estrazione_scontrino", "preparazione_volantino", "estrazione_pagina_volantino"}
)
# Quanto si prevede che costi un `Job` ancora in coda o in corso, per tipo. Il matching di uno
# scontrino aggiunge `COSTO_RIGA_MATCHING_USD` per ogni riga scritta nel suo payload.
STIME_JOB_USD: Mapping[str, Decimal] = {
    "estrazione_scontrino": Decimal("0.003"),
    "matching_scontrino": Decimal("0.005"),
    "preparazione_volantino": Decimal("0.001"),
    "estrazione_pagina_volantino": COSTO_MEDIO_PAGINA_USD,
    "matching_volantino": Decimal("0.03"),
    "matching_offerte_valide": Decimal("0.03"),
    "embedding_offerte": Decimal("0.001"),
}
COSTO_RIGA_MATCHING_USD = Decimal("0.0005")


def stima_matching(righe: int) -> Decimal:
    """Il costo previsto del matching di uno scontrino con quelle righe."""
    return STIME_JOB_USD["matching_scontrino"] + COSTO_RIGA_MATCHING_USD * righe


@dataclass(frozen=True, slots=True)
class Consumo:
    """Ciò che conta per i limiti, letto dai `Job` e dai messaggi della chat: spesa pagata nel
    giorno italiano (dell'utente e di tutti; `Job` più messaggi), `Job` della quota
    (`TIPI_JOB_QUOTA`) dell'utente nel giorno, caricamenti nell'ultima ora e l'istante del più
    vecchio di questi (`None` se nessuno), domande in chat dell'utente nel giorno; poi, sempre
    dell'utente, il costo previsto dei lavori in coda o in corso, pagine di volantino e
    scontrini di oggi, bozze di scontrino e preparazioni di volantino aperte. `conto_attivo`:
    il conto esiste e non è bloccato."""

    spesa_utente: Decimal
    spesa_globale: Decimal
    job_quota_oggi: int
    caricamenti_ultima_ora: int
    primo_caricamento: datetime | None = None
    domande_oggi: int = 0
    previsto_utente: Decimal = Decimal(0)
    pagine_oggi: int = 0
    scontrini_oggi: int = 0
    bozze_aperte: int = 0
    preparazioni_aperte: int = 0
    conto_attivo: bool = True

    @property
    def spesa_per_il_tetto(self) -> Decimal:
        """Pagato di oggi più previsto della coda: ciò che guarda il tetto dell'utente."""
        return self.spesa_utente + self.previsto_utente


@dataclass(frozen=True, slots=True)
class Richiesta:
    """L'azione da ammettere: quanti `Job` della quota accoda (1 per scontrino e preparazione;
    le pagine per la conferma di un volantino e per «Riprova le pagine fallite»; 0 per «Riprova»
    del matching e «Riabbina», che passano solo dai tetti di spesa), se è un caricamento e se è
    una domanda in chat (0 `Job`, conta nella quota delle domande). `scontrino` e `volantino`
    dicono che apre una bozza o una preparazione; `pagine` quante pagine di volantino legge;
    `spesa_stimata` quanto aggiunge al previsto."""

    job_llm: int
    caricamento: bool = False
    domanda_chat: bool = False
    scontrino: bool = False
    volantino: bool = False
    pagine: int = 0
    spesa_stimata: Decimal = Decimal(0)


NUOVO_SCONTRINO = Richiesta(job_llm=1, caricamento=True, scontrino=True)
NUOVO_VOLANTINO = Richiesta(job_llm=1, caricamento=True, volantino=True)

# Una domanda in chat: nessun `Job`, non è un caricamento.
DOMANDA_IN_CHAT = Richiesta(job_llm=0, domanda_chat=True)
# «Riprova» del matching e «Riabbina le offerte»: controllate all'ingresso, non consumano.
FUORI_QUOTA = Richiesta(job_llm=0)


def conferma_volantino(pagine: int) -> Richiesta:
    """La conferma di un volantino da leggere: un `Job` per pagina, col suo costo previsto."""
    return Richiesta(job_llm=pagine, pagine=pagine, spesa_stimata=costo_stimato(pagine))


def conferma_scontrino(righe: int) -> Richiesta:
    """La conferma di una bozza: accoda il matching delle sue righe, fuori dalle quote."""
    return Richiesta(job_llm=0, spesa_stimata=stima_matching(righe))


class Motivo(StrEnum):
    ALLARME_GLOBALE = "allarme_globale"
    TETTO_UTENTE = "tetto_utente"
    QUOTA_DEMO = "quota_demo"
    QUOTA_DEMO_DOMANDE = "quota_demo_domande"
    QUOTA_PAGINE = "quota_pagine"
    QUOTA_SCONTRINI = "quota_scontrini"
    QUOTA_DOMANDE = "quota_domande"
    BOZZE_APERTE = "bozze_aperte"
    PREPARAZIONI_APERTE = "preparazioni_aperte"
    CARICAMENTI = "caricamenti"
    CONTO_NON_ATTIVO = "conto_non_attivo"


@dataclass(frozen=True, slots=True)
class Ammesso:
    """L'azione può accodare il suo lavoro."""


@dataclass(frozen=True, slots=True)
class Rifiutato:
    """L'azione è rifiutata: `spesa` è quella del tetto in causa (pagata da tutti per l'allarme
    globale, dell'utente col previsto altrimenti), `limite` il valore del limite in causa,
    `rimasti` quanto ne resta oggi, `riprova_alle` l'istante in cui si libera un caricamento.
    `per_la_coda`: a passare il tetto dell'utente è il previsto dei suoi lavori in coda, e senza
    quelli l'azione ci starebbe."""

    motivo: Motivo
    spesa: Decimal
    job_richiesti: int
    limite: Decimal | int
    rimasti: int = 0
    riprova_alle: datetime | None = None
    per_la_coda: bool = False

    @property
    def per_spesa(self) -> bool:
        return self.motivo in (Motivo.ALLARME_GLOBALE, Motivo.TETTO_UTENTE)


type Ammissione = Ammesso | Rifiutato


def ammissione(consumo: Consumo, richiesta: Richiesta, *, demo: bool, limiti: Limiti) -> Ammissione:
    """Se l'azione è ammessa, nell'ordine del modulo. Da un conto non attivo, mai. L'allarme
    globale vale a pagato già raggiunto. Il tetto dell'utente anche quando il previsto della
    coda più quello dell'azione lo farebbe superare. Le quote valgono se il consumo di oggi più l'azione le passa: la demo
    ha la sua, in lavori e domande, gli altri quella in pagine, scontrini e domande. I limiti
    sulle bozze e preparazioni aperte non valgono per la demo, che è un account solo per molte
    persone; tetti e caricamenti all'ora valgono per tutti."""

    def rifiutato(
        motivo: Motivo,
        limite: Decimal | int,
        *,
        rimasti: int = 0,
        riprova_alle: datetime | None = None,
        per_la_coda: bool = False,
    ) -> Rifiutato:
        spesa = (
            consumo.spesa_globale
            if motivo is Motivo.ALLARME_GLOBALE
            else consumo.spesa_per_il_tetto
        )
        return Rifiutato(
            motivo, spesa, richiesta.job_llm, limite, rimasti, riprova_alle, per_la_coda
        )

    if not consumo.conto_attivo:
        return rifiutato(Motivo.CONTO_NON_ATTIVO, 0)
    if consumo.spesa_globale >= limiti.allarme_globale_usd:
        return rifiutato(Motivo.ALLARME_GLOBALE, limiti.allarme_globale_usd)

    def oltre_il_tetto(spesa: Decimal) -> bool:
        tetto = limiti.tetto_utente_usd
        return spesa >= tetto or spesa + richiesta.spesa_stimata > tetto

    if oltre_il_tetto(consumo.spesa_per_il_tetto):
        return rifiutato(
            Motivo.TETTO_UTENTE,
            limiti.tetto_utente_usd,
            per_la_coda=not oltre_il_tetto(consumo.spesa_utente),
        )
    if demo:
        if richiesta.domanda_chat and consumo.domande_oggi >= QUOTA_DEMO_DOMANDE:
            return rifiutato(Motivo.QUOTA_DEMO_DOMANDE, QUOTA_DEMO_DOMANDE)
        if richiesta.job_llm and consumo.job_quota_oggi + richiesta.job_llm > QUOTA_DEMO_JOB:
            return rifiutato(Motivo.QUOTA_DEMO, QUOTA_DEMO_JOB)
    else:
        if richiesta.domanda_chat and consumo.domande_oggi >= DOMANDE_GIORNO:
            return rifiutato(Motivo.QUOTA_DOMANDE, DOMANDE_GIORNO)
        if richiesta.pagine and consumo.pagine_oggi + richiesta.pagine > limiti.pagine_giorno:
            return rifiutato(
                Motivo.QUOTA_PAGINE,
                limiti.pagine_giorno,
                rimasti=max(0, limiti.pagine_giorno - consumo.pagine_oggi),
            )
        if richiesta.scontrino and consumo.scontrini_oggi >= limiti.scontrini_giorno:
            return rifiutato(Motivo.QUOTA_SCONTRINI, limiti.scontrini_giorno)
        if richiesta.scontrino and consumo.bozze_aperte >= BOZZE_APERTE_MASSIME:
            return rifiutato(Motivo.BOZZE_APERTE, BOZZE_APERTE_MASSIME)
        if richiesta.volantino and consumo.preparazioni_aperte >= PREPARAZIONI_APERTE_MASSIME:
            return rifiutato(Motivo.PREPARAZIONI_APERTE, PREPARAZIONI_APERTE_MASSIME)
    if richiesta.caricamento and consumo.caricamenti_ultima_ora >= CARICAMENTI_ORA:
        primo = consumo.primo_caricamento
        return rifiutato(
            Motivo.CARICAMENTI,
            CARICAMENTI_ORA,
            riprova_alle=None if primo is None else primo + FINESTRA_CARICAMENTI,
        )
    return Ammesso()


def _dollari(importo: Decimal | int) -> str:
    return f"{importo:.2f}".replace(".", ",")


def messaggio_rifiuto(rifiuto: Rifiutato) -> str:
    """Il messaggio per l'utente: quale limite e quando riprovare (ora italiana)."""
    match rifiuto.motivo:
        case Motivo.CONTO_NON_ATTIVO:
            return MESSAGGIO_SESSIONE_NON_VALIDA
        case Motivo.ALLARME_GLOBALE:
            return "Spesometro ha raggiunto il limite di spesa di oggi per tutti. Riprova domani."
        case Motivo.TETTO_UTENTE if rifiuto.per_la_coda:
            return (
                "Coi lavori che hai in coda arrivi al limite di spesa di oggi "
                f"({_dollari(rifiuto.limite)} $). Aspetta che finiscano e riprova."
            )
        case Motivo.TETTO_UTENTE:
            return (
                f"Hai raggiunto il limite di spesa di oggi ({_dollari(rifiuto.limite)} $). "
                "Riprova domani."
            )
        case Motivo.QUOTA_DEMO:
            return (
                f"L'account demo ha usato i {rifiuto.limite} lavori di oggi "
                f"(questo ne chiede {rifiuto.job_richiesti}). Riprova domani."
            )
        case Motivo.QUOTA_DEMO_DOMANDE:
            return f"L'account demo ha fatto le {rifiuto.limite} domande di oggi. Riprova domani."
        case Motivo.QUOTA_DOMANDE:
            return f"Hai fatto le {rifiuto.limite} domande di oggi. Riprova domani."
        case Motivo.QUOTA_PAGINE:
            pagine = "pagina" if rifiuto.rimasti == 1 else "pagine"
            return (
                f"Oggi puoi ancora leggere {rifiuto.rimasti} {pagine} di volantino (questo ne "
                f"ha {rifiuto.job_richiesti}). Riprova domani o carica meno pagine."
            )
        case Motivo.QUOTA_SCONTRINI:
            return f"Hai caricato i {rifiuto.limite} scontrini di oggi. Riprova domani."
        case Motivo.BOZZE_APERTE:
            return (
                f"Hai già {rifiuto.limite} scontrini da confermare: conferma o scarta quelli "
                "prima di caricarne altri."
            )
        case Motivo.PREPARAZIONI_APERTE:
            return (
                f"Hai già {rifiuto.limite} volantini da confermare: conferma o scarta quelli "
                "prima di caricarne altri."
            )
        case Motivo.CARICAMENTI:
            prima = f"Hai caricato {rifiuto.limite} file nell'ultima ora."
            if rifiuto.riprova_alle is None:
                return f"{prima} Riprova più tardi."
            orario = rifiuto.riprova_alle.astimezone(FUSO_DEI_LIMITI).strftime("%H:%M")
            return f"{prima} Puoi riprovare alle {orario}."


def _positivo[T: (Decimal, int)](
    ambiente: Mapping[str, str], variabile: str, tipo: type[T], predefinito: T
) -> T:
    testo = ambiente.get(variabile, "").strip()
    if not testo:
        return predefinito
    try:
        valore = tipo(testo)
        valido = 0 < valore < float("inf")  # `NaN` confrontato solleva
    except (ValueError, InvalidOperation):
        valido = False
    if not valido:
        raise ValueError(f"{variabile}: serve un numero maggiore di zero")
    return valore


def allarme_da_ambiente(ambiente: Mapping[str, str]) -> Decimal:
    """Il solo allarme globale: la sentinella gira fuori dall'app e non conosce gli altri."""
    return _positivo(
        ambiente, VARIABILE_ALLARME_GLOBALE, Decimal, LIMITI_DEFAULT.allarme_globale_usd
    )


def limiti_da_ambiente(ambiente: Mapping[str, str]) -> Limiti:
    """I limiti dalle variabili d'ambiente; mancante o vuota vale il default. Un valore non
    valido, o due valori incoerenti, sollevano `ValueError` col nome della variabile."""
    predefiniti = LIMITI_DEFAULT
    tetto = _positivo(ambiente, VARIABILE_TETTO_UTENTE, Decimal, predefiniti.tetto_utente_usd)
    allarme = allarme_da_ambiente(ambiente)
    if tetto > allarme:
        raise ValueError(f"{VARIABILE_TETTO_UTENTE} non può superare {VARIABILE_ALLARME_GLOBALE}")
    return Limiti(
        tetto_utente_usd=tetto,
        allarme_globale_usd=allarme,
        pagine_giorno=_positivo(ambiente, VARIABILE_QUOTA_PAGINE, int, predefiniti.pagine_giorno),
        scontrini_giorno=_positivo(
            ambiente, VARIABILE_QUOTA_SCONTRINI, int, predefiniti.scontrini_giorno
        ),
        pagine_catalogo=_positivo(
            ambiente, VARIABILE_QUOTA_PAGINE_CATALOGO, int, predefiniti.pagine_catalogo
        ),
    )


def _mezzanotte(giorno: date) -> datetime:
    return datetime.combine(giorno, time(0), tzinfo=FUSO_DEI_LIMITI)


def giorno_italiano(adesso: datetime) -> tuple[datetime, datetime]:
    """Il giorno italiano di `adesso` come intervallo semiaperto [inizio, fine) in istanti
    assoluti: da mezzanotte a mezzanotte ora italiana (23 o 25 ore al cambio d'ora)."""
    oggi = adesso.astimezone(FUSO_DEI_LIMITI).date()
    return (
        _mezzanotte(oggi).astimezone(UTC),
        _mezzanotte(oggi + timedelta(days=1)).astimezone(UTC),
    )
