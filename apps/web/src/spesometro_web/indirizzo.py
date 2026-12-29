"""L'indirizzo di chi chiama, per i limiti di login e registrazione (S5-16).

Una funzione sola per tutti: vale `X-Real-IP`, l'intestazione che Railway documenta per l'indirizzo
del client e che il suo proxy riscrive a ogni richiesta. `X-Forwarded-For` non si usa: Railway
non la documenta. Se `X-Real-IP` manca dietro un proxy, o non è un indirizzo pubblico, la risposta
è vuota e i limiti per indirizzo non si applicano: un passaggio comune a tutti non deve diventare
un conteggio comune a tutti. `client` conta solo senza nessuna delle due intestazioni (in locale e
nei test).
"""

import ipaddress

from starlette.requests import HTTPConnection

INTESTAZIONE = "x-real-ip"
INTESTAZIONE_DEL_PROXY = "x-forwarded-for"
SCONOSCIUTO = ""


def indirizzo_del_chiamante(connessione: HTTPConnection) -> str:
    valori = connessione.headers.getlist(INTESTAZIONE)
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
