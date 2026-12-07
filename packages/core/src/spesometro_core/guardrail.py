"""Guardrail come regole pure (SPEC §4.2, §4.3; spec guardrail S4; ADR 0030).

Prima di ogni azione dell'utente che accoda lavoro per i modelli l'app legge il consumo (dalla
tabella `job`, in `spesometro_db.guardrail`) e chiede qui se l'azione è ammessa. Ordine dei
controlli: tetto globale → tetto utente → quota demo → caricamenti all'ora. Nessuna query e
nessun orologio: l'istante lo passa chi chiama.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum

from spesometro_core.scontrino import FUSO_DEGLI_SCONTRINI

# Limiti come costanti, non variabili d'ambiente (ADR 0030).
TETTO_UTENTE_USD = Decimal("0.50")
TETTO_GLOBALE_USD = Decimal("2.00")
QUOTA_DEMO_JOB = 30
CARICAMENTI_ORA = 10
FINESTRA_CARICAMENTI = timedelta(minutes=60)

# Il «giorno» dei tetti e della quota: giorno di calendario in Italia, come gli scontrini.
FUSO_DEI_LIMITI = FUSO_DEGLI_SCONTRINI

# I tipi di `Job` che chiamano un `Provider` (fonte unica). Il ricalcolo del magazzino e il grafo
# della lista non chiamano modelli e non contano.
TIPI_JOB_LLM = frozenset(
    {
        "estrazione_scontrino",
        "matching_scontrino",
        "preparazione_volantino",
        "estrazione_pagina_volantino",
        "matching_volantino",
        "matching_offerte_valide",
    }
)
# Un caricamento è il `Job` che nasce da un file dell'utente: scontrino o volantino.
TIPI_CARICAMENTO = frozenset({"estrazione_scontrino", "preparazione_volantino"})


@dataclass(frozen=True, slots=True)
class Consumo:
    """Ciò che conta per i limiti, letto dai `Job`: spesa del giorno italiano (dell'utente e di
    tutti), `Job` LLM dell'utente nel giorno, caricamenti nell'ultima ora e l'istante del più
    vecchio di questi (`None` se nessuno)."""

    spesa_utente: Decimal
    spesa_globale: Decimal
    job_llm_oggi: int
    caricamenti_ultima_ora: int
    primo_caricamento: datetime | None = None


@dataclass(frozen=True, slots=True)
class Richiesta:
    """L'azione da ammettere: quanti `Job` LLM accoda (1 per scontrino, preparazione, riprova,
    riabbina; le pagine per la conferma di un volantino) e se è un caricamento."""

    job_llm: int
    caricamento: bool = False


class Motivo(StrEnum):
    TETTO_GLOBALE = "tetto_globale"
    TETTO_UTENTE = "tetto_utente"
    QUOTA_DEMO = "quota_demo"
    CARICAMENTI = "caricamenti"


@dataclass(frozen=True, slots=True)
class Ammesso:
    """L'azione può accodare il suo lavoro."""


@dataclass(frozen=True, slots=True)
class Rifiutato:
    """L'azione è rifiutata: `spesa` è quella del tetto in causa (globale per il tetto globale,
    dell'utente altrimenti), `riprova_alle` l'istante in cui si libera un caricamento."""

    motivo: Motivo
    spesa: Decimal
    job_richiesti: int
    riprova_alle: datetime | None = None

    @property
    def per_spesa(self) -> bool:
        return self.motivo in (Motivo.TETTO_GLOBALE, Motivo.TETTO_UTENTE)


type Ammissione = Ammesso | Rifiutato


def ammissione(consumo: Consumo, richiesta: Richiesta, *, demo: bool) -> Ammissione:
    """Se l'azione è ammessa. I tetti di spesa valgono quando la spesa li ha già raggiunti (non
    si stima il costo dell'azione); la quota demo se `Job` di oggi + `Job` dell'azione > 30; i
    caricamenti se quelli dell'ultima ora sono già ≥ 10. La demo passa anche dai tetti e dai
    caricamenti, come tutti."""

    def rifiutato(motivo: Motivo, riprova_alle: datetime | None = None) -> Rifiutato:
        spesa = consumo.spesa_globale if motivo is Motivo.TETTO_GLOBALE else consumo.spesa_utente
        return Rifiutato(motivo, spesa, richiesta.job_llm, riprova_alle)

    if consumo.spesa_globale >= TETTO_GLOBALE_USD:
        return rifiutato(Motivo.TETTO_GLOBALE)
    if consumo.spesa_utente >= TETTO_UTENTE_USD:
        return rifiutato(Motivo.TETTO_UTENTE)
    if demo and consumo.job_llm_oggi + richiesta.job_llm > QUOTA_DEMO_JOB:
        return rifiutato(Motivo.QUOTA_DEMO)
    if richiesta.caricamento and consumo.caricamenti_ultima_ora >= CARICAMENTI_ORA:
        primo = consumo.primo_caricamento
        return rifiutato(
            Motivo.CARICAMENTI,
            riprova_alle=None if primo is None else primo + FINESTRA_CARICAMENTI,
        )
    return Ammesso()


def _dollari(importo: Decimal) -> str:
    return f"{importo:.2f}".replace(".", ",")


def messaggio_rifiuto(rifiuto: Rifiutato) -> str:
    """Il messaggio per l'utente: quale limite e quando riprovare (ora italiana)."""
    match rifiuto.motivo:
        case Motivo.TETTO_GLOBALE:
            return "Spesometro ha raggiunto il limite di spesa di oggi per tutti. Riprova domani."
        case Motivo.TETTO_UTENTE:
            return (
                f"Hai raggiunto il limite di spesa di oggi ({_dollari(TETTO_UTENTE_USD)} $). "
                "Riprova domani."
            )
        case Motivo.QUOTA_DEMO:
            return (
                f"L'account demo ha usato i {QUOTA_DEMO_JOB} lavori di oggi "
                f"(questo ne chiede {rifiuto.job_richiesti}). Riprova domani."
            )
        case Motivo.CARICAMENTI:
            prima = f"Hai caricato {CARICAMENTI_ORA} file nell'ultima ora."
            if rifiuto.riprova_alle is None:
                return f"{prima} Riprova più tardi."
            orario = rifiuto.riprova_alle.astimezone(FUSO_DEI_LIMITI).strftime("%H:%M")
            return f"{prima} Puoi riprovare alle {orario}."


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
