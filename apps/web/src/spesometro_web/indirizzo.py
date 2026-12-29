"""L'indirizzo di chi chiama, per i limiti di login e registrazione (S5-16).

Vale l'ultima voce di `X-Forwarded-For`, scritta dal salto più vicino a noi; le altre le può
scrivere chiunque. Se l'intestazione c'è, `client` non si usa mai: uvicorn lo ricava dalla prima
voce. Se il salto più vicino mettesse un indirizzo solo per tutti, i limiti sarebbero comuni.
"""

from starlette.requests import HTTPConnection

INTESTAZIONE = "x-forwarded-for"


def indirizzo_del_chiamante(connessione: HTTPConnection) -> str:
    valori = connessione.headers.getlist(INTESTAZIONE)
    if valori:
        return valori[-1].rsplit(",", 1)[-1].strip()
    return connessione.client.host if connessione.client else ""
