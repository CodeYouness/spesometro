"""Testata proposta dal modello, costo stimato e volantino non incluso (ticket 04)."""

from typing import Any

from nicegui.testing import User
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import risposta_finta
from spesometro_web.storage import StorageFinto

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    Fabbrica,
    entra,
    esegui_tutto,
    immagini,
    invia,
    preparazione_della_pagina,
    righe,
    scrivi,
    worker,
)

IPERCOOP = {
    "catena": "coop",
    "insegna": "Ipercoop",
    "validita_da": "2026-11-23",
    "validita_a": "2026-12-03",
    "tipo": "settimanale",
}


async def _prepara(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto, risposta: Any, pagine: int = 3
) -> None:
    await entra(user)
    await invia(user, immagini(pagine))
    await user.should_see(marker="stato-preparazione", retries=ATTESA)
    w, provider = worker(fabbrica, storage_volantini, [risposta])
    await esegui_tutto(w)
    assert len(provider.chiamate) == 1
    await user.should_see(marker="conferma-testata", retries=ATTESA)


def _valore(user: User, marker: str) -> Any:
    return user.find(marker=marker).elements.pop().value  # type: ignore[attr-defined]


async def test_testata_proposta_compila_i_campi_e_ipercoop_e_proposto_non_incluso(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _prepara(user, fabbrica, storage_volantini, risposta_finta(IPERCOOP))
    job_id = preparazione_della_pagina(user)

    assert _valore(user, "campo-catena") == "coop"
    assert _valore(user, "campo-insegna") == "Ipercoop"
    assert _valore(user, "campo-validita-da") == "2026-11-23"
    assert _valore(user, "campo-incluso") is False
    await user.should_see("Pagine: 3")
    await user.should_see("Costo stimato dell'estrazione: meno di 0,01 USD")
    [job] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["versione_prompt"] == "testata-volantino-v1"
    assert float(job["risultato"]["costo_usd"]) > 0
    assert job["risultato"]["testata"]["insegna"] == "Ipercoop"


async def test_conferma_non_inclusa_salva_il_flyer_senza_pagine_e_svuota_il_bucket(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _prepara(user, fabbrica, storage_volantini, risposta_finta(IPERCOOP))

    user.find(marker="conferma-testata").click()

    await user.should_see("Non incluso: nessuna offerta estratta", retries=ATTESA)
    [flyer] = await righe(fabbrica, "SELECT incluso, insegna, numero_pagine FROM flyer")
    assert (flyer["incluso"], flyer["insegna"], flyer["numero_pagine"]) == (False, "Ipercoop", 3)
    assert await righe(fabbrica, "SELECT id FROM job WHERE tipo <> 'preparazione_volantino'") == []
    assert storage_volantini.oggetti == {}


async def test_proposta_fallita_lascia_i_campi_vuoti_e_la_preparazione_da_confermare(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _prepara(
        user,
        fabbrica,
        storage_volantini,
        risposta_finta("{}", motivo_arresto=MotivoArresto.RIFIUTO),
    )
    await user.should_see("Testata non proposta: compila i campi.")
    assert _valore(user, "campo-catena") in ("", None)
    assert _valore(user, "campo-incluso") is True


async def test_catena_altra_e_validita_mancante_respinte_alla_conferma(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _prepara(user, fabbrica, storage_volantini, risposta_finta({"catena": "altra"}))

    user.find(marker="conferma-testata").click()
    await user.should_see("Solo i volantini di Lidl, Eurospin e Coop si possono salvare.")
    scrivi(user, "campo-catena", "eurospin")
    user.find(marker="conferma-testata").click()
    await user.should_see("Servono le date di inizio e fine validità.")
    assert await righe(fabbrica, "SELECT id FROM flyer") == []
