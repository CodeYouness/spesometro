"""Chat sui dati (ADR 0031): la pagina `/chat`, dietro il login.

`mount_ui` la registra con `registra_pagine`, passando la session factory dell'unico engine,
l'orologio dell'app e il provider della chat (Mistral, con `MISTRAL_API_KEY`), che fa anche gli
embedding della ricerca nei volantini. Senza provider la pagina dice «Chat non configurata».
Il percorso è un link della home.
"""

from spesometro_core.provider.chat import Incorporatore, ProviderChat
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.chat import pagina
from spesometro_web.chat.pagina import PERCORSO_CHAT
from spesometro_web.orologio import Orologio

__all__ = ["PERCORSO_CHAT", "registra_pagine"]


def registra_pagine(
    *,
    session_factory: FabbricaSessioni,
    orologio: Orologio,
    provider: ProviderChat | None,
    incorporatore: Incorporatore | None,
) -> None:
    pagina.registra(
        session_factory=session_factory,
        orologio=orologio,
        provider=provider,
        incorporatore=incorporatore,
    )
