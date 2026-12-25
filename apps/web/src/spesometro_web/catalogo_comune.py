"""Consegna del catalogo comune (ADR 0039), dalla passata oraria del worker.

Eccezione dichiarata ad ADR 0030 («il worker non legge i limiti»): una consegna accoda un
abbinamento pagato da noi senza che l'utente l'abbia chiesto, quindi si ferma ai tetti di spesa.
"""

import logging
import uuid
from datetime import datetime

from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.catalogo_comune import consegna, da_consegnare
from spesometro_db.coda import FabbricaSessioni

from spesometro_web.guardrail import SENZA_QUOTA, verifica_ammissione

log = logging.getLogger(__name__)

CONSEGNE_A_PASSATA = 20


async def consegna_catalogo(
    session_factory: FabbricaSessioni,
    *,
    catalogo_user_id: uuid.UUID,
    demo_user_id: uuid.UUID | None,
    adesso: datetime,
) -> int:
    """Al più `CONSEGNE_A_PASSATA` copie, una per utente: la passata dopo vede già la spesa del
    suo abbinamento. Chi è al tetto si salta senza togliere il posto agli altri. Restituisce
    quanti volantini ha copiato."""
    voci = await da_consegnare(
        session_factory,
        catalogo_user_id=catalogo_user_id,
        esclusi=() if demo_user_id is None else (demo_user_id,),
        oggi=oggi_in_italia(adesso),
    )
    copiati = 0
    for voce in voci:
        if copiati >= CONSEGNE_A_PASSATA:
            break
        rifiuto = await verifica_ammissione(
            session_factory, user_id=voce.user_id, richiesta=SENZA_QUOTA, adesso=adesso
        )
        if rifiuto is None:
            copiati += await consegna(session_factory, catalogo_user_id=catalogo_user_id, voce=voce)
    if copiati:
        log.info("Catalogo comune: %d volantini consegnati", copiati)
    return copiati
