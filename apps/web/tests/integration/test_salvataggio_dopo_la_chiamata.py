"""Dopo una chiamata pagata (S5-13): l'esito si salva anche se la connessione cade un momento, e un
volantino finito ha sempre il suo abbinamento."""

import uuid
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any

import anthropic
import httpx2
import pytest
from spesometro_core.provider.base import MotivoArresto, RispostaProvider
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda, coda, crea_profilo, prendi_prossimo
from spesometro_db.volantini import completa_pagina
from spesometro_web.salvataggio import Worker, crea_worker
from spesometro_web.salvataggio.esecuzione import TIPO_ESTRAZIONE
from spesometro_web.storage import StorageFinto
from spesometro_web.volantini.pulizie import recupera_abbinamenti
from sqlalchemy import exc as sqlalchemy_exc
from sqlalchemy import text

from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    UID,
    Fabbrica,
    crea_flyer,
    offerta,
    pagina_sintetica,
    righe,
    risposta_pagina,
    volantino_in_estrazione,
)

PAGINA = "estrazione_pagina_volantino"
MATCHING = "SELECT stato FROM job WHERE tipo = 'matching_volantino' ORDER BY stato"
SCONTRINO = {
    "catena": "lidl",
    "data": "2026-11-02",
    "ora": "18:45",
    "totale": "2.58",
    "righe": [{"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "2.58"}],
}


class _FabbricaCheCade:
    """La session factory vera, che per `cadute` volte trova la connessione caduta."""

    def __init__(self, fabbrica: Fabbrica) -> None:
        self._fabbrica = fabbrica
        self.cadute = 0

    def __call__(self) -> Any:
        if self.cadute:
            self.cadute -= 1
            raise sqlalchemy_exc.OperationalError("UPDATE job", {}, Exception("caduta"))
        return self._fabbrica()


class _ProviderPoiCade(ProviderFinto):
    """Risponde, e da quel momento la connessione al database cade per `cadute` volte."""

    def __init__(
        self, risposte: Sequence[RispostaProvider | Exception], fabbrica: _FabbricaCheCade, n: int
    ) -> None:
        super().__init__(risposte)
        self._fabbrica, self._cadute = fabbrica, n

    async def genera(self, *args: Any, **kwargs: Any) -> RispostaProvider:
        risposta = await super().genera(*args, **kwargs)
        self._fabbrica.cadute, self._cadute = self._cadute, 0
        return risposta


@pytest.fixture(autouse=True)
def _senza_attesa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coda, "ATTESA_SECONDO_TENTATIVO_S", 0)


def _worker(
    fabbrica: Fabbrica,
    risposte: Sequence[RispostaProvider | Exception],
    *,
    cadute: int = 0,
    storage: StorageFinto | None = None,
    storage_volantini: StorageFinto | None = None,
) -> tuple[Worker, ProviderFinto]:
    che_cade = _FabbricaCheCade(fabbrica)
    provider = _ProviderPoiCade(risposte, che_cade, cadute)
    return (
        crea_worker(
            session_factory=che_cade,  # type: ignore[arg-type]
            storage=storage or StorageFinto(),
            provider=provider,
            orologio=lambda: ADESSO,
            storage_volantini=storage_volantini,
        ),
        provider,
    )


async def _scontrino_in_coda(fabbrica: Fabbrica, storage: StorageFinto) -> uuid.UUID:
    await crea_profilo(fabbrica, UID)
    storage.oggetti["originale"] = pagina_sintetica(1)
    return await accoda(
        fabbrica, user_id=UID, tipo=TIPO_ESTRAZIONE, payload={"percorso": "originale"}
    )


# --- Secondo tentativo di salvataggio ---------------------------------------------------------


async def test_una_caduta_breve_non_fa_ripagare_lo_scontrino(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _scontrino_in_coda(fabbrica, storage)
    w, provider = _worker(fabbrica, [risposta_finta(SCONTRINO)], cadute=1, storage=storage)

    assert await w.passo()

    [job] = await righe(fabbrica, "SELECT * FROM job")
    assert (job["stato"], job["tentativi"]) == ("done", 1)
    assert "costo_tentativi_usd" not in job["risultato"]
    assert len(provider.chiamate) == 1


async def test_se_il_salvataggio_non_riesce_lo_scontrino_torna_in_coda_col_costo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _scontrino_in_coda(fabbrica, storage)
    w, provider = _worker(fabbrica, [risposta_finta(SCONTRINO)], cadute=2, storage=storage)

    assert await w.passo()

    [job] = await righe(fabbrica, "SELECT * FROM job")
    assert (job["stato"], job["tentativi"]) == ("pending", 1)
    assert Decimal(job["risultato"]["costo_tentativi_usd"]) > 0
    assert len(provider.chiamate) == 1
    assert "originale" in storage.oggetti


async def test_una_caduta_breve_non_fa_ripagare_la_pagina(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, provider = _worker(
        fabbrica, [risposta_pagina(offerta())], cadute=1, storage_volantini=storage_volantini
    )

    assert await w.passo()

    [pagina] = await righe(fabbrica, "SELECT * FROM job WHERE tipo = :t", t=PAGINA)
    assert (pagina["stato"], pagina["risultato"]["offerte_salvate"]) == ("done", 1)
    assert "costo_tentativi_usd" not in pagina["risultato"]
    assert len(await righe(fabbrica, "SELECT id FROM offer")) == 1
    assert [m["stato"] for m in await righe(fabbrica, MATCHING)] == ["pending"]
    assert len(provider.chiamate) == 1


async def test_se_il_salvataggio_non_riesce_la_pagina_torna_in_coda_col_costo(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    w, _ = _worker(
        fabbrica, [risposta_pagina(offerta())], cadute=2, storage_volantini=storage_volantini
    )

    assert await w.passo()

    [pagina] = await righe(fabbrica, "SELECT * FROM job WHERE tipo = :t", t=PAGINA)
    assert pagina["stato"] == "pending"
    assert Decimal(pagina["risultato"]["costo_tentativi_usd"]) > 0
    assert await righe(fabbrica, "SELECT id FROM offer") == []
    assert await righe(fabbrica, MATCHING) == []


async def test_una_richiesta_rifiutata_dal_fornitore_chiude_la_pagina_al_primo_tentativo(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    richiesta = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    rifiuto = anthropic.BadRequestError(
        "rifiutata", response=httpx2.Response(400, request=richiesta), body=None
    )
    w, _ = _worker(fabbrica, [rifiuto], storage_volantini=storage_volantini)

    assert await w.passo()

    [pagina] = await righe(fabbrica, "SELECT * FROM job WHERE tipo = :t", t=PAGINA)
    assert (pagina["stato"], pagina["tentativi"]) == ("failed", 1)
    assert pagina["errore"] == "BadRequestError"
    assert [m["stato"] for m in await righe(fabbrica, MATCHING)] == ["pending"]


# --- Fine della pagina in una transazione -----------------------------------------------------


@pytest.mark.parametrize(
    "risposta",
    [
        risposta_pagina(offerta()),
        risposta_finta("Non posso.", motivo_arresto=MotivoArresto.RIFIUTO),
    ],
    ids=["letta", "rifiutata"],
)
async def test_l_ultima_pagina_non_si_chiude_senza_il_suo_abbinamento(
    fabbrica: Fabbrica,
    storage_volantini: StorageFinto,
    monkeypatch: pytest.MonkeyPatch,
    risposta: RispostaProvider,
) -> None:
    await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)

    async def non_accoda(*args: object, **kwargs: object) -> None:
        raise RuntimeError("accodamento non riuscito")

    monkeypatch.setattr("spesometro_db.volantini.accoda_in_sessione", non_accoda)
    w, _ = _worker(fabbrica, [risposta], storage_volantini=storage_volantini)

    assert await w.passo()

    [pagina] = await righe(fabbrica, "SELECT stato FROM job WHERE tipo = :t", t=PAGINA)
    assert pagina["stato"] in ("pending", "running")  # mai chiusa
    assert await righe(fabbrica, "SELECT id FROM offer") == []


async def test_un_esecuzione_arrivata_tardi_non_riscrive_le_offerte(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await volantino_in_estrazione(fabbrica, storage_volantini, pagine=1)
    tardi = await prendi_prossimo(fabbrica, [PAGINA], adesso=ADESSO)
    assert tardi is not None
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET stato = 'pending', lease_scade_il = NULL WHERE id = :id"),
            {"id": tardi.id},
        )
    w, _ = _worker(fabbrica, [risposta_pagina(offerta())], storage_volantini=storage_volantini)
    assert await w.passo()
    prima = await righe(fabbrica, "SELECT * FROM offer")
    assert len(prima) == 1

    scritto = await completa_pagina(
        fabbrica, tardi, flyer_id=flyer_id, pagina=1, offerte=[], risultato={}
    )

    assert scritto is False
    assert await righe(fabbrica, "SELECT * FROM offer") == prima
    assert len(await righe(fabbrica, MATCHING)) == 1


# --- Recupero orario --------------------------------------------------------------------------


async def _finito_senza_abbinamento(fabbrica: Fabbrica, storage: StorageFinto) -> uuid.UUID:
    """Com'era prima di S5-13 se il processo si fermava tra la chiusura e l'accodamento."""
    flyer_id = await volantino_in_estrazione(fabbrica, storage, pagine=2)
    async with fabbrica() as session, session.begin():
        await session.execute(text("UPDATE job SET stato = 'done' WHERE tipo = :t"), {"t": PAGINA})
    return flyer_id


async def _recupera(fabbrica: Fabbrica, *esclusi: uuid.UUID, giorni: int = 0) -> int:
    return await recupera_abbinamenti(
        fabbrica, adesso=ADESSO + timedelta(days=giorni), esclusi=esclusi
    )


async def test_un_volantino_finito_senza_abbinamento_lo_riceve_una_volta_sola(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await _finito_senza_abbinamento(fabbrica, storage_volantini)

    assert await _recupera(fabbrica) == 1
    assert await _recupera(fabbrica) == 0

    [job] = await righe(fabbrica, "SELECT * FROM job WHERE tipo = 'matching_volantino'")
    assert (job["user_id"], job["payload"]) == (UID, {"flyer_id": str(flyer_id)})


@pytest.mark.parametrize("stato", ["pending", "running", "done", "failed"])
async def test_un_abbinamento_gia_partito_non_si_rifa(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, stato: str
) -> None:
    flyer_id = await _finito_senza_abbinamento(fabbrica, storage_volantini)
    job_id = await accoda(
        fabbrica, user_id=UID, tipo="matching_volantino", payload={"flyer_id": str(flyer_id)}
    )
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET stato = :s WHERE id = :id"), {"s": stato, "id": job_id}
        )

    assert await _recupera(fabbrica) == 0


@pytest.mark.parametrize("stato", ["pending", "running"])
async def test_con_una_pagina_aperta_si_aspetta(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, stato: str
) -> None:
    await _finito_senza_abbinamento(fabbrica, storage_volantini)
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET stato = :s WHERE tipo = :t AND payload->>'pagina' = '2'"),
            {"s": stato, "t": PAGINA},
        )

    assert await _recupera(fabbrica) == 0


async def test_il_recupero_non_tocca_scaduti_esclusi_dal_confronto_e_copie(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    flyer_id = await _finito_senza_abbinamento(fabbrica, storage_volantini)
    await crea_flyer(fabbrica, UID)  # nessun `Job` di pagina, come i volantini dell'account demo

    assert await _recupera(fabbrica, giorni=5) == 0  # valido fino al 29/11
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE flyer SET incluso = false WHERE id = :id"), {"id": flyer_id}
        )
    assert await _recupera(fabbrica) == 0


async def test_il_recupero_non_accoda_mai_sull_account_demo(
    fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _finito_senza_abbinamento(fabbrica, storage_volantini)

    assert await _recupera(fabbrica, UID) == 0
    assert await righe(fabbrica, MATCHING) == []


@pytest.mark.parametrize("demo", [False, True], ids=["account vero", "account demo"])
async def test_la_passata_oraria_fa_il_recupero(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, demo: bool
) -> None:
    await _finito_senza_abbinamento(fabbrica, storage_volantini)
    w = crea_worker(
        session_factory=fabbrica,
        storage=StorageFinto(),
        provider=ProviderFinto([]),
        orologio=lambda: ADESSO,
        storage_volantini=storage_volantini,
        demo_user_id=UID if demo else None,
    )

    await w._pulisci_se_tocca()

    assert len(await righe(fabbrica, MATCHING)) == (0 if demo else 1)
