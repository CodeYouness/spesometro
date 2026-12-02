"""Matching delle righe di uno scontrino confermato: esecuzione del `Job` nel worker.

L'orchestrazione sta in `spesometro_db.matching`; qui il tipo di `Job`, il payload, il
`risultato` e la politica degli errori (`esecuzione`).
"""

from spesometro_web.matching.esecuzione import TIPO_MATCHING, esegui_matching, payload_matching

__all__ = ["TIPO_MATCHING", "esegui_matching", "payload_matching"]
