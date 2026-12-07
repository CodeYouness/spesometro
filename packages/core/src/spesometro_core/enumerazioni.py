"""Insiemi chiusi di valori del dominio (ADR 0014).

Fonte unica: il pacchetto del database li usa per generare i CHECK.
"""

from enum import StrEnum


class Catena(StrEnum):
    LIDL = "lidl"
    EUROSPIN = "eurospin"
    COOP = "coop"
    ALTRA = "altra"


class Attributo(StrEnum):
    MAIALE = "maiale"
    CARNE = "carne"
    PESCE = "pesce"
    ALCOL = "alcol"
    GLUTINE = "glutine"
    LATTOSIO = "lattosio"
    FRUTTA_A_GUSCIO = "frutta_a_guscio"


class TipoEsclusione(StrEnum):
    ALLERGIA = "allergia"
    DIETA = "dieta"


class UnitaBase(StrEnum):
    KG = "kg"
    L = "L"
    PEZZO = "pezzo"


class UnitaDiVendita(StrEnum):
    PEZZO = "pezzo"
    PESO_VARIABILE = "peso_variabile"


class TipoDurata(StrEnum):
    SCADENZA_REALE = "scadenza_reale"
    DURATA_STIMATA = "durata_stimata"
    NON_DEPERIBILE = "non_deperibile"


class Fonte(StrEnum):
    """Origine di un dato estratto o dedotto (provenienza)."""

    VOLANTINO = "volantino"
    SCONTRINO = "scontrino"
    UMANO = "umano"
    REGOLA = "regola"


class StatoProvenienza(StrEnum):
    AUTO = "auto"
    RIVISTO = "rivisto"
    RIFIUTATO = "rifiutato"


class TipoVolantino(StrEnum):
    SETTIMANALE = "settimanale"
    CATALOGO = "catalogo"


class CondizioneOfferta(StrEnum):
    NESSUNA = "nessuna"
    CARTA_FEDELTA = "carta_fedelta"
    MULTI_ACQUISTO = "multi_acquisto"


class LivelloConfidenza(StrEnum):
    """Affidabilità qualitativa della stima di magazzino (non la `confidenza` di provenienza)."""

    BASSA = "bassa"
    MEDIA = "media"
    ALTA = "alta"


class TipoFeedback(StrEnum):
    """Feedback dell'utente sul magazzino (ADR 0029): «Ne ho ancora» o «È finito»."""

    NE_HO_ANCORA = "ne_ho_ancora"
    FINITO = "finito"


class StatoJob(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class StatoListaSpesa(StrEnum):
    """Stato di una `shopping_list` (ADR 0026)."""

    PROPOSTA = "proposta"
    APPROVATA = "approvata"
    SCARTATA = "scartata"


class RuoloChat(StrEnum):
    """Chi ha scritto un messaggio della chat: la domanda dell'utente o la risposta."""

    UTENTE = "utente"
    ASSISTENTE = "assistente"
