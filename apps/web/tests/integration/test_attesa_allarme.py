"""Allarme globale di spesa: il worker aspetta e le pagine lo dicono (S5-12, ADR 0030).

Sopra l'allarme i `Job` che pagano un modello restano `pending`; il ricalcolo, che non costa, va
avanti. L'allarme guarda solo il pagato del giorno italiano: a mezzanotte la coda riparte da sola,
anche se la sua stima è più alta dell'allarme. Postgres usa e getta, esecutori finti.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_db import accoda, crea_profilo
from spesometro_db.models import Job
from spesometro_web.guardrail import LetturaAllarme
from spesometro_web.salvataggio.worker import Worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import delete, insert

from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    ATTESA,
    UID,
    Fabbrica,
    entra,
    righe,
    volantino_in_estrazione,
)

ESTRAZIONE = "estrazione_scontrino"
RICALCOLO = "ricalcolo_magazzino"
IN_ATTESA = "Estrazione in attesa: limite di spesa di oggi raggiunto"


class OrologioMobile:
    def __init__(self, adesso: datetime) -> None:
        self.adesso = adesso

    def __call__(self) -> datetime:
        return self.adesso


async def _pagato(fabbrica: Fabbrica, costo: str, quando: datetime = ADESSO) -> None:
    await crea_profilo(fabbrica, UID)
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Job).values(
                user_id=UID,
                tipo=ESTRAZIONE,
                payload={},
                stato="done",
                risultato={"costo_usd": costo},
                creato_il=quando,
            )
        )


def _worker(fabbrica: Fabbrica, orologio: OrologioMobile) -> tuple[Worker, list[str]]:
    eseguiti: list[str] = []

    async def esegui(job) -> None:
        eseguiti.append(job.tipo)

    worker = Worker(
        session_factory=fabbrica,
        esecutori={ESTRAZIONE: esegui, RICALCOLO: esegui},
        orologio=orologio,
        priorita=(ESTRAZIONE, RICALCOLO),
        allarme=LetturaAllarme(fabbrica, orologio),
    )
    return worker, eseguiti


async def test_sopra_l_allarme_si_prende_solo_il_ricalcolo_e_sotto_si_riprende(
    _dipendenze_di_test: None, fabbrica: Fabbrica, caplog: pytest.LogCaptureFixture
) -> None:
    await _pagato(fabbrica, "5.00")
    await accoda(fabbrica, user_id=UID, tipo=ESTRAZIONE, payload={})
    await accoda(fabbrica, user_id=UID, tipo=RICALCOLO, payload={})
    orologio = OrologioMobile(ADESSO)
    worker, eseguiti = _worker(fabbrica, orologio)

    with caplog.at_level(logging.WARNING, logger="spesometro_web.salvataggio.worker"):
        assert await worker.passo() is True
        assert await worker.passo() is False
        assert eseguiti == [RICALCOLO]
        in_coda = await righe(fabbrica, "SELECT tentativi FROM job WHERE stato = 'pending'")
        assert [r["tentativi"] for r in in_coda] == [0]
        assert len([r for r in caplog.records if "llarme globale" in r.getMessage()]) == 1

        async with fabbrica() as session, session.begin():
            await session.execute(delete(Job).where(Job.stato == "done"))
        assert await worker.passo() is False  # la lettura vale un minuto
        orologio.adesso += timedelta(minutes=1)
        assert await worker.passo() is True

    assert eseguiti == [RICALCOLO, ESTRAZIONE]
    assert len([r for r in caplog.records if "llarme globale" in r.getMessage()]) == 2


async def test_il_giorno_dopo_la_coda_riparte_anche_se_la_stima_supera_l_allarme(
    _dipendenze_di_test: None, fabbrica: Fabbrica
) -> None:
    sera = datetime(2026, 11, 25, 22, 59, tzinfo=UTC)  # le 23:59 in Italia
    await _pagato(fabbrica, "5.00", sera)
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Job),
            [
                {
                    "user_id": UID,
                    "tipo": "matching_scontrino",
                    "payload": {"righe": 150},
                    "creato_il": sera,
                }
                for _ in range(190)  # 0,08 $ l'uno: 15,20 $ previsti
            ],
        )
    await accoda(fabbrica, user_id=UID, tipo=ESTRAZIONE, payload={})
    orologio = OrologioMobile(sera)
    worker, eseguiti = _worker(fabbrica, orologio)
    assert await worker.passo() is False

    orologio.adesso = sera + timedelta(minutes=1)

    assert await worker.passo() is True
    assert eseguiti == [ESTRAZIONE]


def _intervalli(user: User) -> list[float]:
    assert user.client is not None
    return [
        e.interval
        for e in user.client.elements.values()
        if isinstance(e, ui.timer) and "ricontrollo-sessione" not in e._markers
    ]


async def test_la_pagina_dello_scontrino_dice_che_aspetta_e_rilegge_piano(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _pagato(fabbrica, "5.00")
    job_id = await accoda(fabbrica, user_id=UID, tipo=ESTRAZIONE, payload={})
    await entra(user)

    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see(IN_ATTESA, retries=ATTESA)
    assert 30.0 in _intervalli(user)


async def test_sotto_l_allarme_la_pagina_dello_scontrino_resta_quella_di_sempre(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _pagato(fabbrica, "4.99")
    job_id = await accoda(fabbrica, user_id=UID, tipo=ESTRAZIONE, payload={})
    await entra(user)

    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see("Estrazione in attesa", retries=ATTESA)
    await user.should_not_see(IN_ATTESA)
    assert 30.0 not in _intervalli(user)


@pytest.mark.parametrize(("pagato", "attende"), [("4.99", False), ("5.00", True)])
async def test_la_pagina_del_volantino_dice_se_aspetta(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto, pagato: str, attende: bool
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini)
    await _pagato(fabbrica, pagato)
    await entra(user)

    await user.open(f"/volantini/{flyer_id}")

    await user.should_see(marker="volantino-stato", retries=ATTESA)
    if attende:
        await user.should_see(marker="volantino-attesa")
    else:
        await user.should_not_see(marker="volantino-attesa")
    assert (30.0 in _intervalli(user)) is attende


async def test_la_preparazione_in_attesa_rilegge_piano_con_il_testo_di_sempre(
    user: User, fabbrica: Fabbrica
) -> None:
    await _pagato(fabbrica, "5.00")
    job_id: uuid.UUID = await accoda(
        fabbrica, user_id=UID, tipo="preparazione_volantino", payload={}
    )
    await entra(user)

    await user.open(f"/volantini/preparazione/{job_id}")

    await user.should_see("Preparazione in attesa", retries=ATTESA)
    assert 30.0 in _intervalli(user)
