"""Provider di visione: un'operazione sola, implementazioni intercambiabili (ADR 0012).

Questo pacchetto NON è riesportato da `spesometro_core/__init__.py`: le implementazioni
importano gli SDK (e quindi `httpx2`), che `core` non deve caricare con i moduli puri.
Si importa per percorso esplicito: `spesometro_core.provider.base`, `.anthropic_provider`, ...
"""
