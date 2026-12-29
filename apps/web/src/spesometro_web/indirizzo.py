"""L'indirizzo di chi chiama, per i limiti di login e registrazione (S5-16).

Una funzione sola per tutti: vale l'ultima voce di `X-Forwarded-For`, quella del salto più vicino a
noi. Se quella voce non è un indirizzo pubblico (una rete interna, o un valore che non è un
indirizzo) la risposta è vuota e i limiti per indirizzo non si applicano: un passaggio comune a
tutti non deve diventare un conteggio comune a tutti. `client` conta solo se l'intestazione manca
(in locale e nei test).
"""

import ipaddress

from starlette.requests import HTTPConnection

INTESTAZIONE = "x-forwarded-for"
SCONOSCIUTO = ""


def indirizzo_del_chiamante(connessione: HTTPConnection) -> str:
    valori = connessione.headers.getlist(INTESTAZIONE)
    if not valori:
        return connessione.client.host if connessione.client else SCONOSCIUTO
    voce = valori[-1].rsplit(",", 1)[-1].strip()
    try:
        pubblico = ipaddress.ip_address(voce).is_global
    except ValueError:
        return SCONOSCIUTO
    return voce if pubblico else SCONOSCIUTO
