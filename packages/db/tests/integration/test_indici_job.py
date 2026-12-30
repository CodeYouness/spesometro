"""Gli indici di `job` servono le query che girano di continuo (migrazione 0012, S5-17).

Si leggono gli usi contati da Postgres dopo aver chiamato le funzioni vere, non un piano di una
query ricopiata. La spesa del giorno resta una scansione: filtra su un istante dentro il JSON.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from spesometro_db import create_engine, create_session_factory, prendi_prossimo
from spesometro_db.coda import interrompi_lease_scaduti
from spesometro_db.guardrail import consumo

ADESSO = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
USI = "SELECT indexrelname, idx_scan FROM pg_stat_user_indexes WHERE relname = 'job'"


async def test_worker_lease_e_caricamenti_usano_gli_indici(
    migrated, database_url: str, sql
) -> None:
    uid = uuid.uuid4()

    def semina() -> None:
        sql("INSERT INTO app_user (id) VALUES ($1)", uid)
        sql(
            "INSERT INTO job (id, user_id, tipo, stato, creato_il, lease_scade_il)"
            " SELECT gen_random_uuid(), $1, 'estrazione_scontrino',"
            " CASE WHEN n <= 5 THEN 'pending' WHEN n <= 10 THEN 'running' ELSE 'done' END,"
            " $2::timestamptz - n * interval '10 minutes',"
            " CASE WHEN n BETWEEN 6 AND 10 THEN $2::timestamptz + interval '1 hour' END"
            " FROM generate_series(1, 20000) AS n",
            uid,
            ADESSO,
        )
        sql("ANALYZE job")

    await asyncio.to_thread(semina)
    engine = create_engine(database_url, pool_size=1)
    try:
        fabbrica = create_session_factory(engine)
        assert await prendi_prossimo(fabbrica, ["estrazione_scontrino"], adesso=ADESSO)
        await interrompi_lease_scaduti(fabbrica, adesso=ADESSO + timedelta(minutes=1))
        async with fabbrica() as session:
            await consumo(session, user_id=uid, adesso=ADESSO)
    finally:
        await engine.dispose()  # alla chiusura la connessione consegna i suoi conteggi

    usi = {r["indexrelname"]: r["idx_scan"] for r in await asyncio.to_thread(sql, USI)}
    assert usi["ix_job_da_prendere"] > 0
    assert usi["ix_job_in_corso"] > 0
    assert usi["ix_job_user_id_creato_il"] > 0
