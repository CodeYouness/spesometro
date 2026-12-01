"""Test dell'eval: mai tracce LangSmith (né rete né chiavi).

LangSmith legge `LANGSMITH_TRACING` una volta sola e la mette in cache: va impostata prima di
qualunque chiamata decorata, quindi qui a livello di modulo e non in una fixture.
"""

import os

os.environ["LANGSMITH_TRACING"] = "false"
