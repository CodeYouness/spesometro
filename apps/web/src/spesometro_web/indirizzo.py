"""L'indirizzo di chi chiama, per i limiti di login e registrazione (S5-16).

Una funzione sola per tutti. L'intestazione giusta dipende da chi ospita l'app, e la dice
`INTESTAZIONE_INDIRIZZO` (ADR 0047): `x-real-ip` (default) su Railway, che la documenta e la
riscrive a ogni richiesta; `cf-connecting-ip` su Render, che toglie la prima e scrive questa.
Quella dell'altro ospite non si legge mai: lì chi chiama potrebbe scriverla a mano.
`X-Forwarded-For` non si usa: si può falsificare. Se l'intestazione manca dietro un proxy, o non è
un indirizzo pubblico, la risposta è vuota e i limiti per indirizzo non si applicano: un passaggio
comune a tutti non deve diventare un conteggio comune a tutti. `client` conta solo senza nessuna
delle due intestazioni (in locale e nei test).
"""

import ipaddress
import os
from collections.abc import Mapping

from starlette.requests import HTTPConnection

VARIABILE_INTESTAZIONE = "INTESTAZIONE_INDIRIZZO"
INTESTAZIONE_PREDEFINITA = "x-real-ip"
INTESTAZIONI_AMMESSE = (INTESTAZIONE_PREDEFINITA, "cf-connecting-ip")
VARIABILE_RENDER = "RENDER"  # la mette Render in ogni servizio
INTESTAZIONE_DEL_PROXY = "x-forwarded-for"
SCONOSCIUTO = ""


def intestazione_indirizzo(ambiente: Mapping[str, str]) -> str:
    """L'intestazione da leggere. Un valore ignoto, o nessun valore su Render, è un `ValueError`
    che ferma l'avvio: col default sbagliato i limiti si spegnerebbero senza dirlo."""
    valore = ambiente.get(VARIABILE_INTESTAZIONE, "").strip().lower()
    if not valore and not ambiente.get(VARIABILE_RENDER):
        return INTESTAZIONE_PREDEFINITA
    if valore not in INTESTAZIONI_AMMESSE:
        raise ValueError(f"{VARIABILE_INTESTAZIONE}: usa {' oppure '.join(INTESTAZIONI_AMMESSE)}")
    return valore


def indirizzo_del_chiamante(connessione: HTTPConnection) -> str:
    valori = connessione.headers.getlist(intestazione_indirizzo(os.environ))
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
