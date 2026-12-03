"""Scarto della preparazione: esito `scartata` e file eliminati (come lo scarto della bozza)."""

import uuid

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.volantini import chiudi_preparazione

from spesometro_web.storage import Storage
from spesometro_web.volantini.caricamento import elimina_file


async def scarta_preparazione(
    session_factory: FabbricaSessioni, storage: Storage, *, user_id: uuid.UUID, job_id: uuid.UUID
) -> bool:
    """`True` se la preparazione era da confermare ed è scartata. I file si eliminano dopo il
    commit; se lo Storage non risponde ci pensano le pulizie."""
    file = await chiudi_preparazione(session_factory, user_id=user_id, job_id=job_id)
    if file is None:
        return False
    await elimina_file(storage, file, job_id=job_id)
    return True
