"""L'indirizzo di chi chiama, per i limiti di login e registrazione (S5-16).

Una funzione sola per tutti: vale l'intestazione che il proxy dell'hosting riscrive a ogni
richiesta, scelta con `INTESTAZIONE_INDIRIZZO`: `x-real-ip` (Railway, il default) oppure
`cf-connecting-ip` (Render, dietro Cloudflare, ADR 0047). Se ne legge una sola, perché l'altra
la può scrivere chi chiama. `X-Forwarded-For` non si usa, per lo stesso motivo. Se l'intestazione
manca dietro un proxy, o non è un indirizzo pubblico, la risposta è vuota e i limiti per indirizzo
non si applicano: un passaggio comune a tutti non deve diventare un conteggio comune a tutti.
`client` conta solo senza nessuna delle due intestazioni (in locale e nei test).
"""

import ipaddress
import os
from collections.abc import Mapping

from starlette.requests import HTTPConnection

VARIABILE = "INTESTAZIONE_INDIRIZZO"
INTESTAZIONI_AMMESSE = ("x-real-ip", "cf-connecting-ip")
INTESTAZIONE_DEL_PROXY = "x-forwarded-for"
SCONOSCIUTO = ""


def intestazione_da_ambiente(ambiente: Mapping[str, str]) -> str:
    """Mancante o vuota vale `x-real-ip`; un valore non ammesso ferma l'avvio."""
    valore = ambiente.get(VARIABILE, "").strip().lower() or INTESTAZIONI_AMMESSE[0]
    if valore not in INTESTAZIONI_AMMESSE:
        ammesse = " oppure ".join(INTESTAZIONI_AMMESSE)
        raise RuntimeError(f"Variabile d'ambiente {VARIABILE} non valida: usa {ammesse}")
    return valore


INTESTAZIONE = intestazione_da_ambiente(os.environ)


def indirizzo_del_chiamante(
    connessione: HTTPConnection, *, intestazione: str = INTESTAZIONE
) -> str:
    valori = connessione.headers.getlist(intestazione)
    if not valori:
        if INTESTAZIONE_DEL_PROXY in connessione.headers:
            return SCONOSCIUTO
        return connessione.client.host if connessione.client else SCONOSCIUTO
    voce = valori[-1].strip()
    try:
        pubblico = ipaddress.ip_address(voce).is_global
    except ValueError:
        return SCONOSCIUTO
    return voce if pubblico else SCONOSCIUTO
