"""Controllo dei guardrail agli ingressi che accodano lavoro per i modelli (ADR 0030).

Caricamento di scontrini e volantini, conferma di un volantino, «Riprova» del matching, «Riprova
le pagine fallite» e «Riabbina le offerte» chiamano `verifica_ammissione` prima di caricare file
o accodare: legge il consumo dai `Job` (`spesometro_db.guardrail`) e applica le regole di
`spesometro_core.guardrail`. I `Job` accodati da altri `Job` o in automatico non passano di qui;
il worker non lo legge mai.

Controllo e accodamento non sono atomici: due azioni nello stesso istante possono superare un
limite di un'unità (accettato, 1 worker e pochi utenti).
"""

import uuid
from datetime import datetime

from spesometro_core.guardrail import (
    Richiesta,
    Rifiutato,
    ammissione,
)
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.guardrail import consumo, segnala_rifiuto
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_web.demo import e_account_demo

CARICAMENTO = Richiesta(job_llm=1, caricamento=True)
UN_JOB = Richiesta(job_llm=1)


async def verifica_in_sessione(
    session: AsyncSession, *, user_id: uuid.UUID, richiesta: Richiesta, adesso: datetime
) -> Rifiutato | None:
    """`None` se l'azione è ammessa, altrimenti il rifiuto (già segnalato nel log se per
    spesa). Nella sessione di chi chiama, per chi controlla dentro la sua transazione."""
    letto = await consumo(session, user_id=user_id, adesso=adesso)
    esito = ammissione(letto, richiesta, demo=e_account_demo(user_id))
    if isinstance(esito, Rifiutato):
        segnala_rifiuto(esito, user_id=user_id, adesso=adesso)
        return esito
    return None


async def verifica_ammissione(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    richiesta: Richiesta,
    adesso: datetime,
) -> Rifiutato | None:
    """Come `verifica_in_sessione`, in una sessione sua."""
    async with session_factory() as session:
        return await verifica_in_sessione(
            session, user_id=user_id, richiesta=richiesta, adesso=adesso
        )
