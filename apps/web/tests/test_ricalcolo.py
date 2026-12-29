"""Ricalcolo del magazzino dopo il matching e la revisione, senza database (ticket 05 di
magazzino-lista): un ricalcolo fallito dà `False` e non rompe chi lo chiama; `CancelledError`
sale sempre."""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
import sqlalchemy.exc as sqlalchemy_exc
from spesometro_core.decisione_matching import Passo
from spesometro_core.matching_modello import VERSIONE_PROMPT_MATCHING
from spesometro_core.provider.finto import ProviderFinto
from spesometro_db import JobPreso
from spesometro_db.guardrail import ControlloSpesa
from spesometro_db.matching import EsitoMatching, EsitoRigaMatching
from spesometro_web.guardrail import limiti_di
from spesometro_web.matching import TIPO_MATCHING, esecuzione, payload_matching
from spesometro_web.ricalcolo import Ricalcolo, ricalcola_magazzino_dopo

UTENTE = uuid.uuid4()
OGGI = date(2026, 11, 25)


def _database_giu() -> object:
    raise sqlalchemy_exc.OperationalError("SELECT 1", None, ConnectionError("rete giù"))


async def test_un_errore_del_database_da_false_e_finisce_nei_log_col_solo_tipo(
    caplog: pytest.LogCaptureFixture,
) -> None:
    riuscito = await ricalcola_magazzino_dopo(_database_giu, UTENTE, OGGI)  # type: ignore[arg-type]

    assert riuscito is False
    assert "OperationalError" in caplog.text
    assert "rete giù" not in caplog.text


def _cancellato() -> object:
    raise asyncio.CancelledError


async def test_la_cancellazione_sale_sempre() -> None:
    with pytest.raises(asyncio.CancelledError):
        await ricalcola_magazzino_dopo(_cancellato, UTENTE, OGGI)  # type: ignore[arg-type]


# Dopo il `Job` di matching: `abbina_scontrino`, `completa` e `fallisci` finti (niente database).

RECEIPT = uuid.uuid4()
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


def _job() -> JobPreso:
    return JobPreso(
        id=uuid.uuid4(),
        user_id=UTENTE,
        tipo=TIPO_MATCHING,
        payload=payload_matching(RECEIPT, 1),
        tentativi=1,
    )


def _esito(*passi: Passo | None) -> EsitoMatching:
    return EsitoMatching(
        receipt_id=RECEIPT,
        righe=tuple(EsitoRigaMatching(uuid.uuid4(), passo) for passo in passi),
        modello="mistral-small-2603",
        versione_prompt=VERSIONE_PROMPT_MATCHING,
        costo_usd=Decimal("0"),
        tempo_s=0.1,
    )


@dataclass
class _Coda:
    """Le scritture del `Job` registrate al posto del database."""

    completati: list[JobPreso] = field(default_factory=list)
    falliti: list[JobPreso] = field(default_factory=list)


@pytest.fixture
def coda(monkeypatch: pytest.MonkeyPatch) -> _Coda:
    coda = _Coda()

    async def completa(session_factory: object, job: JobPreso, risultato: object) -> bool:
        coda.completati.append(job)
        return True

    async def fallisci(session_factory: object, job: JobPreso, errore: str) -> bool:
        coda.falliti.append(job)
        return True

    monkeypatch.setattr(esecuzione, "completa", completa)
    monkeypatch.setattr(esecuzione, "fallisci", fallisci)
    return coda


def _abbina(monkeypatch: pytest.MonkeyPatch, esito: EsitoMatching) -> None:
    async def abbina_scontrino(*args: object, **kwargs: object) -> EsitoMatching:
        return esito

    monkeypatch.setattr(esecuzione, "abbina_scontrino", abbina_scontrino)


async def _esegui(ricalcola: Ricalcolo, job: JobPreso) -> None:
    await esecuzione.esegui_matching(
        job,
        session_factory=_database_giu,  # type: ignore[arg-type]
        provider=ProviderFinto([]),
        orologio=lambda: ADESSO,
        ricalcola=ricalcola,
    )


async def test_il_matching_riceve_i_tetti_di_spesa_in_vigore(
    coda: _Coda, monkeypatch: pytest.MonkeyPatch
) -> None:
    ricevuti: list[object] = []

    async def abbina_scontrino(*args: object, **kwargs: object) -> EsitoMatching:
        ricevuti.append(kwargs["controllo"])
        return _esito(None)

    monkeypatch.setattr(esecuzione, "abbina_scontrino", abbina_scontrino)

    await _esegui(ricalcola_magazzino_dopo, _job())

    assert ricevuti == [ControlloSpesa(limiti_di(UTENTE), ADESSO)]


async def test_un_ricalcolo_fallito_non_fa_fallire_il_job_di_matching(
    coda: _Coda, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Il ricalcolo vero col database giù: `ricalcola_magazzino_dopo` gestisce l'errore e dà
    # False (una sola protezione); il `Job` resta completato e il log dice quale `Job`.
    _abbina(monkeypatch, _esito(Passo.MODELLO_NUOVO, None))

    job = _job()
    await _esegui(ricalcola_magazzino_dopo, job)

    assert coda.completati == [job]
    assert coda.falliti == []
    assert "OperationalError" in caplog.text
    assert f"Job {job.id}: magazzino non ricalcolato" in caplog.text
    assert "rete giù" not in caplog.text


async def test_il_ricalcolo_non_si_chiama_se_nessuna_riga_e_stata_trattata(
    coda: _Coda, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Righe tutte rimaste da abbinare, o nessuna riga (matching rieseguito): nulla di scritto.
    _abbina(monkeypatch, _esito(None, None))
    chiamate: list[tuple[uuid.UUID, date]] = []

    async def ricalcolo(session_factory: object, user_id: uuid.UUID, oggi: date) -> bool:
        chiamate.append((user_id, oggi))
        return True

    job = _job()
    await _esegui(ricalcolo, job)  # type: ignore[arg-type]
    _abbina(monkeypatch, _esito())
    await _esegui(ricalcolo, _job())  # type: ignore[arg-type]

    assert chiamate == []
    assert len(coda.completati) == 2


async def test_una_riga_messa_da_parte_basta_per_ricalcolare(
    coda: _Coda, monkeypatch: pytest.MonkeyPatch
) -> None:
    _abbina(monkeypatch, _esito(Passo.NON_PRODOTTO, None))
    chiamate: list[tuple[uuid.UUID, date]] = []

    async def ricalcolo(session_factory: object, user_id: uuid.UUID, oggi: date) -> bool:
        chiamate.append((user_id, oggi))
        return True

    await _esegui(ricalcolo, _job())  # type: ignore[arg-type]

    # Il giorno italiano dell'orologio del `Job`.
    assert chiamate == [(UTENTE, OGGI)]


async def test_la_cancellazione_durante_il_ricalcolo_sale(
    coda: _Coda, monkeypatch: pytest.MonkeyPatch
) -> None:
    _abbina(monkeypatch, _esito(Passo.ALIAS))

    async def ricalcolo(session_factory: object, user_id: uuid.UUID, oggi: date) -> bool:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await _esegui(ricalcolo, _job())  # type: ignore[arg-type]
