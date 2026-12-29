"""L'indirizzo di chi chiama, per i limiti di login e registrazione (S5-16).

Una funzione sola per tutti: vale l'ultima voce di `X-Forwarded-For`, quella del salto più vicino a
noi. `client` conta solo se l'intestazione manca (in locale e nei test).
"""

from starlette.requests import HTTPConnection

INTESTAZIONE = "x-forwarded-for"


def indirizzo_del_chiamante(connessione: HTTPConnection) -> str:
    valori = connessione.headers.getlist(INTESTAZIONE)
    if valori:
        return valori[-1].rsplit(",", 1)[-1].strip()
    return connessione.client.host if connessione.client else ""
