"""«È un prodotto»: una riga messa da parte dalla regola torna da abbinare e il matching del suo
scontrino si accoda nella stessa transazione.

La scrittura sulla riga è `spesometro_db.revisione.segna_come_prodotto`; l'accodamento è quello
di «riprova» (`matching.riprova`: `matching_in_corso`, `accoda_matching`), con lo scontrino
bloccato fino al commit: mai un secondo `Job` se uno è già `pending` o `running`. Un `Job`
`pending` leggerà la riga quando parte. Uno `running` l'ha già letta senza di lei e non la
abbina: la riga resta da abbinare e, finito quel `Job`, la home offre «riprova» per il suo
scontrino.
"""

import uuid

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.revisione import segna_come_prodotto

from spesometro_web.matching.riprova import accoda_matching, matching_in_corso


async def rimetti_da_abbinare(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, receipt_line_id: uuid.UUID
) -> bool:
    """«È un prodotto» sulla riga `receipt_line_id` dell'utente `user_id`, con il matching del suo
    scontrino accodato se non è già in corso; tutto o niente. `False` (nulla scritto né
    accodato) se la riga non è dell'utente o non è messa da parte."""
    async with session_factory() as session, session.begin():
        receipt_id = await segna_come_prodotto(
            session, user_id=user_id, receipt_line_id=receipt_line_id
        )
        if receipt_id is None:
            return False
        if not await matching_in_corso(session, user_id=user_id, receipt_id=receipt_id):
            await accoda_matching(session, user_id=user_id, receipt_id=receipt_id)
    return True
