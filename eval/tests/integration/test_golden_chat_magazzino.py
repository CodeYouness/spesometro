"""Le attese sul magazzino del golden set della chat contro il database seminato (ticket 08).

`scorte_dello_scenario` applica le regole del magazzino alle righe dello scenario; qui si
controlla che dia lo stesso stato che il tool `magazzino` legge dopo il seed
(`magazzino_per_chat`: `voci_magazzino` + `scorta`), gruppo per gruppo. Dati sintetici della
demo (ADR 0011, 0028).
"""

import uuid
from datetime import date

import pytest
from spesometro_db import create_engine, create_session_factory
from spesometro_db.chat import magazzino_per_chat
from spesometro_db.demo.scenario import scenario
from spesometro_db.demo.seed import ripristina_demo
from spesometro_eval.golden_chat import scorte_dello_scenario


@pytest.mark.parametrize("oggi", [date(2026, 12, 8), date(2026, 12, 20)])
@pytest.mark.usefixtures("migrated")
async def test_scorte_dello_scenario_come_il_tool(database_url: str, oggi: date) -> None:
    engine = create_engine(database_url, pool_size=2)
    try:
        fabbrica = create_session_factory(engine)
        user_id = uuid.uuid4()
        await ripristina_demo(fabbrica, user_id=user_id, oggi=oggi)
        async with fabbrica() as session:
            voci = await magazzino_per_chat(
                session, user_id=user_id, oggi=oggi, solo_in_esaurimento=False
            )
    finally:
        await engine.dispose()

    dal_tool = {v.gruppo: (v.probabilmente_finito, v.giorni_alla_fine) for v in voci}
    dallo_scenario = {
        sc.gruppo.nome: (sc.probabilmente_finito, sc.giorni_alla_fine)
        for sc in scorte_dello_scenario(scenario(oggi)).values()
    }
    assert dallo_scenario == dal_tool
