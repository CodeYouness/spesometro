"""Adattamento del JSON Schema ai limiti dei servizi con output strutturato.

Chi chiama un `Provider` passa sempre lo schema intero (con minimi, massimi, default...): la
validazione vera resta quella Pydantic. Qui si tolgono le parole chiave che i servizi rifiutano e
si chiudono gli oggetti (`additionalProperties: false`). Riusabile da altri provider.
"""

import copy
from collections.abc import Mapping
from typing import Any

# Parole chiave che i servizi con output strutturato rifiutano (o ignorano male).
PAROLE_RIFIUTATE = frozenset(
    {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "default",
        "title",
    }
)
FORMATI_AMMESSI = frozenset(
    {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}
)
# Sotto queste chiavi i valori sono mappe nome -> schema: i nomi non sono parole chiave.
_MAPPE_DI_SCHEMI = frozenset({"properties", "$defs", "definitions"})


def adatta_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Copia dello schema senza le parole chiave rifiutate e con gli oggetti chiusi."""
    return _adatta(copy.deepcopy(dict(schema)))


def _adatta(nodo: Any) -> Any:
    if isinstance(nodo, list):
        return [_adatta(elemento) for elemento in nodo]
    if not isinstance(nodo, dict):
        return nodo
    risultato: dict[str, Any] = {}
    for chiave, valore in nodo.items():
        if chiave in PAROLE_RIFIUTATE:
            continue
        if chiave == "format" and valore not in FORMATI_AMMESSI:
            continue
        if chiave in _MAPPE_DI_SCHEMI:
            risultato[chiave] = {nome: _adatta(sotto) for nome, sotto in valore.items()}
        else:
            risultato[chiave] = _adatta(valore)
    if risultato.get("type") == "object":
        risultato["additionalProperties"] = False
    return risultato
