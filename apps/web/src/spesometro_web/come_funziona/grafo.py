"""Il grafo LangGraph della lista in Mermaid, generato dal grafo vero (rifiniture 06).

`costruisci_grafo` con `checkpointer=None` e nessuna dipendenza: la sola struttura, nessun
nodo eseguito. `draw_mermaid()` dà nodi e archi; qui si tolgono la configurazione e i colori di
LangGraph e si mettono quelli di DESIGN.md: carta e tratteggio per i nodi della macchina, blu
penna e bordo pieno per «approvazione», dove decidi tu (l'`interrupt`).
"""

import re
from functools import cache
from typing import Any

from spesometro_web.lista.grafo import costruisci_grafo

INIZIO, FINE = "__start__", "__end__"
NODO_PERSONA = "approvazione"

# Mermaid usa i suoi font: Martian Mono è già caricato dalla pagina (DESIGN.md, nel repo).
CONFIGURAZIONE: dict[str, Any] = {
    "theme": "base",
    "flowchart": {"curve": "linear", "htmlLabels": False},
    "themeVariables": {
        "fontFamily": "'Martian Mono', monospace",
        "fontSize": "13px",
        "primaryColor": "#FFFFFF",
        "primaryTextColor": "#16161A",
        "primaryBorderColor": "#16161A",
        "lineColor": "#56534C",
    },
}
_STILE = (
    "\tclassDef default fill:#FFFFFF,stroke:#16161A,stroke-width:1px,"
    "stroke-dasharray:4 3,color:#16161A\n"
    "\tclassDef first fill:#E4E5E2,stroke:#16161A,color:#16161A\n"
    "\tclassDef last fill:#E4E5E2,stroke:#16161A,color:#16161A\n"
    "\tclassDef persona fill:#FFFFFF,stroke:#1B3FA6,stroke-width:2px,color:#1B3FA6\n"
    f"\tclass {NODO_PERSONA} persona\n"
)
_NODO = re.compile(r"^\s*(\w+)[(\[]")
_ARCO = re.compile(r"^\s*(\w+)\s*-\.?->\s*(\w+);?\s*$")


def _grezzo() -> str:
    grafo = costruisci_grafo(
        session_factory=None,  # type: ignore[arg-type]
        ricalcolo=None,  # type: ignore[arg-type]
        checkpointer=None,  # type: ignore[arg-type]
    )
    return grafo.get_graph().draw_mermaid()


@cache
def mermaid_della_lista() -> str:
    """Il grafo in Mermaid con lo stile di DESIGN.md; inizio e fine in italiano."""
    righe = []
    for riga in _grezzo().splitlines():
        if riga.strip().startswith("classDef"):
            continue
        righe.append(riga)
    testo = "\n".join(righe)
    # Senza il blocco `config` di LangGraph: la configurazione la passa la pagina.
    testo = re.sub(r"\A---\n.*?\n---\n", "", testo, flags=re.DOTALL)
    testo = testo.replace(f"{INIZIO}([<p>{INIZIO}</p>])", f"{INIZIO}([inizio])")
    testo = testo.replace(f"{FINE}([<p>{FINE}</p>])", f"{FINE}([fine])")
    return testo.rstrip() + "\n" + _STILE


def nodi(testo: str) -> set[str]:
    return {m.group(1) for riga in testo.splitlines() if (m := _NODO.match(riga))}


def archi(testo: str) -> set[tuple[str, str]]:
    return {(m.group(1), m.group(2)) for riga in testo.splitlines() if (m := _ARCO.match(riga))}
