"""Coda dei `Job` con lease su Postgres (ticket salvataggio-scontrino 03)."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_core import StatoJob
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.coda import (
    RITARDO_RIPRESA_ALL_AVVIO,
    accoda,
    completa,
    completa_in_sessione,
    fallisci,
    libera_lease_scaduti,
    misura_esecuzione,
    prendi_prossimo,
    riaccoda_all_avvio,
    riaccoda_interrotto,
    rimetti_in_coda,
    segna_spesa,
    stato_del_job,
)
from spesometro_db.conti import ContoNonAttivo
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

Fabbrica = async_sessionmaker[AsyncSession]

ESTRAZIONE = "estrazione_scontrino"
RICALCOLO = "ricalcolo_notturno"
ADESSO = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def _job(fabbrica: Fabbrica, job_id: uuid.UUID) -> RowMapping:
    async with fabbrica() as session:
        return (
            (
                await session.execute(
                    text(
                        "SELECT stato, tentativi, lease_scade_il, risultato, errore"
                        " FROM job WHERE id = :id"
                    ),
                    {"id": job_id},
                )
            )
            .mappings()
            .one()
        )


async def test_la_presa_imposta_running_incrementa_i_tentativi_e_fissa_il_lease(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={"impronta": "abc"})

    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    assert preso is not None
    assert preso.id == job_id
    assert preso.user_id == utente
    assert preso.tipo == ESTRAZIONE
    assert preso.payload == {"impronta": "abc"}
    assert preso.tentativi == 1
    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "running"
    assert riga["tentativi"] == 1
    assert riga["lease_scade_il"] == datetime(2026, 12, 4, 10, 5, tzinfo=UTC)


async def test_si_puo_accodare_con_un_id_scelto_prima(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Serve a chi deve conoscere l'id prima dell'inserimento (percorso nello Storage).
    scelto = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None, job_id=scelto)

    assert job_id == scelto
    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    assert preso is not None
    assert preso.id == scelto


async def test_due_prese_concorrenti_su_un_solo_job_lo_danno_a_una_sola(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)

    prese = await asyncio.gather(
        prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO),
        prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO),
    )

    ottenute = [p for p in prese if p is not None]
    assert [p.id for p in ottenute] == [job_id]
    assert (await _job(fabbrica, job_id))["tentativi"] == 1


async def test_viene_preso_per_primo_il_job_piu_vecchio(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    nuovo = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={"n": 2})
    vecchio = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={"n": 1})
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET creato_il = now() - interval '1 hour' WHERE id = :id"),
            {"id": vecchio},
        )

    primo = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    secondo = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    assert primo is not None and primo.id == vecchio
    assert secondo is not None and secondo.id == nuovo
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO) is None


async def test_un_job_di_un_tipo_non_richiesto_non_viene_preso(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    altro = await accoda(fabbrica, user_id=utente, tipo=RICALCOLO, payload=None)

    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO) is None
    riga = await _job(fabbrica, altro)
    assert riga["stato"] == "pending"
    assert riga["tentativi"] == 0
    assert riga["lease_scade_il"] is None
    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE, RICALCOLO], adesso=ADESSO)
    assert preso is not None and preso.id == altro


async def test_completa_porta_a_done_con_il_risultato_e_azzera_il_lease(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    await completa(fabbrica, job_id, {"esito": "da_confermare", "costo_usd": "0.0042"})

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "done"
    assert riga["risultato"] == {"esito": "da_confermare", "costo_usd": "0.0042"}
    assert riga["lease_scade_il"] is None
    assert riga["errore"] is None
    async with fabbrica() as session:
        esito = await session.scalar(
            text("SELECT risultato ->> 'esito' FROM job WHERE id = :id"), {"id": job_id}
        )
    assert esito == "da_confermare"


async def test_fallisci_porta_a_failed_subito_con_l_errore(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    await fallisci(fabbrica, job_id, "RifiutoDelModello")

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "failed"
    assert riga["errore"] == "RifiutoDelModello"
    assert riga["tentativi"] == 1
    assert riga["lease_scade_il"] is None
    assert riga["risultato"] is None
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO) is None


async def test_fallisci_conserva_un_risultato_parziale_come_il_costo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    await fallisci(fabbrica, job_id, "OutputNonValido", risultato={"costo_usd": "0.0031"})

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "failed"
    assert riga["errore"] == "OutputNonValido"
    assert riga["risultato"] == {"costo_usd": "0.0031"}


async def test_un_lease_scaduto_con_tentativi_residui_torna_pending_e_si_riprende(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    assert await libera_lease_scaduti(fabbrica, adesso=ADESSO + timedelta(minutes=4)) == 0
    assert (await _job(fabbrica, job_id))["stato"] == "running"

    dopo = ADESSO + timedelta(minutes=5)
    assert await libera_lease_scaduti(fabbrica, adesso=dopo) == 1
    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "pending"
    assert riga["lease_scade_il"] is None
    assert riga["tentativi"] == 1

    ripreso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=dopo)
    assert ripreso is not None and ripreso.id == job_id
    assert ripreso.tentativi == 2


async def test_al_terzo_lease_scaduto_il_job_diventa_failed(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    istante = ADESSO
    for _ in range(3):
        assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=istante) is not None
        istante += timedelta(minutes=6)
        await libera_lease_scaduti(fabbrica, adesso=istante)

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "failed"
    assert riga["tentativi"] == 3
    assert riga["lease_scade_il"] is None
    assert "lease" in riga["errore"]
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=istante) is None


async def test_rimetti_in_coda_torna_pending_poi_al_terzo_tentativo_failed_con_l_errore(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)

    istante = ADESSO
    for tentativo in (1, 2):
        assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=istante) is not None
        stato = await rimetti_in_coda(fabbrica, job_id, "ConnectError", adesso=istante)
        assert stato is StatoJob.PENDING
        riga = await _job(fabbrica, job_id)
        assert riga["stato"] == "pending"
        assert riga["tentativi"] == tentativo
        assert riga["lease_scade_il"] == istante + timedelta(seconds=30 * tentativo)
        istante = riga["lease_scade_il"]

    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=istante) is not None
    stato = await rimetti_in_coda(fabbrica, job_id, "ConnectError", adesso=istante)
    assert stato is StatoJob.FAILED

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "failed"
    assert riga["tentativi"] == 3
    assert riga["errore"] == "ConnectError"
    assert riga["lease_scade_il"] is None
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=istante) is None


async def test_un_job_rimesso_in_coda_si_riprende_solo_finita_l_attesa(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Un errore passeggero (Storage 503 per pochi secondi) non va riprovato subito.
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    await rimetti_in_coda(fabbrica, job_id, "ErroreStorage", adesso=ADESSO)

    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO) is None
    prima = ADESSO + timedelta(seconds=29)
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=prima) is None
    assert (await _job(fabbrica, job_id))["tentativi"] == 1

    ripreso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO + timedelta(seconds=30))
    assert ripreso is not None and ripreso.id == job_id
    assert ripreso.tentativi == 2


async def test_un_job_in_attesa_non_blocca_quelli_dopo_di_lui(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    in_attesa = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    await rimetti_in_coda(fabbrica, in_attesa, "ErroreStorage", adesso=ADESSO)
    nuovo = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)

    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    assert preso is not None and preso.id == nuovo


async def test_la_liberazione_dei_lease_non_tocca_un_job_in_attesa_del_nuovo_tentativo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    await rimetti_in_coda(fabbrica, job_id, "ErroreStorage", adesso=ADESSO)
    prima = await _job(fabbrica, job_id)

    assert await libera_lease_scaduti(fabbrica, adesso=ADESSO + timedelta(days=1)) == 0

    assert await _job(fabbrica, job_id) == prima


async def test_la_liberazione_dei_lease_non_tocca_job_di_altri_stati(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    in_coda = await accoda(fabbrica, user_id=utente, tipo=RICALCOLO, payload=None)
    fatto = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    await completa(fabbrica, fatto, {"esito": "da_confermare"})

    assert await libera_lease_scaduti(fabbrica, adesso=ADESSO + timedelta(days=1)) == 0
    assert (await _job(fabbrica, in_coda))["stato"] == "pending"
    assert (await _job(fabbrica, fatto))["stato"] == "done"


# --- Un'esecuzione arrivata tardi non scrive -----------------------------------------------


async def _rieseguito_e_confermato(fabbrica: Fabbrica, utente: uuid.UUID) -> uuid.UUID:
    """Un `Job` la cui prima esecuzione ha superato il lease: liberato, rieseguito, confermato."""
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    dopo = ADESSO + timedelta(minutes=6)
    await libera_lease_scaduti(fabbrica, adesso=dopo)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=dopo)
    await completa(fabbrica, job_id, {"esito": "confermata", "receipt_id": "r"})
    return job_id


async def test_un_completamento_arrivato_tardi_non_sovrascrive_la_bozza_confermata(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await _rieseguito_e_confermato(fabbrica, utente)
    prima = await _job(fabbrica, job_id)

    scritto = await completa(fabbrica, job_id, {"esito": "da_confermare"})

    assert await _job(fabbrica, job_id) == prima
    assert scritto is False


async def test_un_fallimento_arrivato_tardi_non_scrive(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await _rieseguito_e_confermato(fabbrica, utente)
    prima = await _job(fabbrica, job_id)

    scritto = await fallisci(fabbrica, job_id, "RifiutoDelModello", risultato={"x": 1})

    assert await _job(fabbrica, job_id) == prima
    assert scritto is False


async def test_un_job_non_piu_running_non_si_rimette_in_coda(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await _rieseguito_e_confermato(fabbrica, utente)
    prima = await _job(fabbrica, job_id)

    stato = await rimetti_in_coda(fabbrica, job_id, "ConnectError", adesso=ADESSO)

    assert await _job(fabbrica, job_id) == prima
    assert stato is None


async def test_l_esecuzione_superata_da_una_ripresa_dopo_il_riavvio_non_scrive(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Deploy sovrapposto: il vecchio processo esegue ancora il `Job` quando il nuovo lo rimette
    # in coda all'avvio e, passati i 180 s, lo riprende. Il `Job` è di nuovo `running`, ma con un
    # tentativo in più: l'esito del vecchio processo non deve scrivere.
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    vecchio = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    await riaccoda_all_avvio(fabbrica, adesso=ADESSO)
    nuovo = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO + RITARDO_RIPRESA_ALL_AVVIO)
    assert vecchio is not None and nuovo is not None and nuovo.id == job_id
    prima = await _job(fabbrica, job_id)

    assert await completa(fabbrica, vecchio, {"esito": "da_confermare"}) is False
    async with fabbrica() as session, session.begin():
        assert await completa_in_sessione(session, vecchio, {"giorno": "x"}) is False
    assert await fallisci(fabbrica, vecchio, "RifiutoDelModello") is False
    assert await rimetti_in_coda(fabbrica, vecchio, "ConnectError", adesso=ADESSO) is None
    assert await riaccoda_interrotto(fabbrica, vecchio) is False
    assert await _job(fabbrica, job_id) == prima

    assert await completa(fabbrica, nuovo, {"esito": "da_confermare"}) is True
    assert (await _job(fabbrica, job_id))["stato"] == "done"


async def test_stato_del_job_solo_dell_utente(fabbrica: Fabbrica, utente: uuid.UUID) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    job_id = await accoda(fabbrica, user_id=utente, tipo=RICALCOLO, payload=None)

    async with fabbrica() as session:
        assert await stato_del_job(session, job_id=job_id, user_id=utente) is StatoJob.PENDING
        # Di un altro utente o inesistente: `None`, mai lo stato di un `Job` altrui.
        assert await stato_del_job(session, job_id=job_id, user_id=altro) is None
        assert await stato_del_job(session, job_id=uuid.uuid4(), user_id=utente) is None

    await prendi_prossimo(fabbrica, [RICALCOLO], adesso=ADESSO)
    await completa(fabbrica, job_id, {})
    async with fabbrica() as session:
        assert await stato_del_job(session, job_id=job_id, user_id=utente) is StatoJob.DONE


PAGINA = "estrazione_pagina_volantino"
MATCHING = "matching_scontrino"


async def test_con_la_priorita_lo_scontrino_passa_davanti_al_volantino_gia_in_coda(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    pagina = await accoda(fabbrica, user_id=utente, tipo=PAGINA, payload=None)
    scontrino = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    matching = await accoda(fabbrica, user_id=utente, tipo=MATCHING, payload=None)
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET creato_il = now() - interval '1 hour' WHERE id = :id"),
            {"id": pagina},
        )
    tipi = [ESTRAZIONE, MATCHING, PAGINA]
    priorita = [ESTRAZIONE, MATCHING]

    prese = [await prendi_prossimo(fabbrica, tipi, adesso=ADESSO, priorita=priorita) for _ in tipi]

    assert [p.id for p in prese if p is not None] == [scontrino, matching, pagina]


async def test_senza_priorita_resta_fifo(fabbrica: Fabbrica, utente: uuid.UUID) -> None:
    pagina = await accoda(fabbrica, user_id=utente, tipo=PAGINA, payload=None)
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET creato_il = now() - interval '1 hour' WHERE id = :id"),
            {"id": pagina},
        )
    await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)

    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE, PAGINA], adesso=ADESSO)

    assert preso is not None and preso.id == pagina


async def test_all_avvio_i_running_tornano_pending_con_attesa_senza_toccare_i_tentativi(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    orfano = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    in_attesa = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    avvio = ADESSO + timedelta(seconds=10)

    assert len(await riaccoda_all_avvio(fabbrica, adesso=avvio)) == 1

    riga = await _job(fabbrica, orfano)
    assert riga["stato"] == "pending"
    assert riga["tentativi"] == 1
    assert riga["lease_scade_il"] == avvio + RITARDO_RIPRESA_ALL_AVVIO
    assert (await _job(fabbrica, in_attesa))["stato"] == "pending"
    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=avvio)
    assert preso is not None and preso.id == in_attesa
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=avvio) is None
    ripreso = await prendi_prossimo(
        fabbrica, [ESTRAZIONE], adesso=avvio + RITARDO_RIPRESA_ALL_AVVIO
    )
    assert ripreso is not None and ripreso.id == orfano


async def test_all_avvio_un_orfano_a_tentativi_esauriti_diventa_failed(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET stato = 'running', tentativi = 3 WHERE id = :id"), {"id": job_id}
        )

    await riaccoda_all_avvio(fabbrica, adesso=ADESSO)

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "failed"
    assert riga["errore"]


async def test_un_job_interrotto_dalla_cancellazione_torna_pending_subito(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)

    assert await riaccoda_interrotto(fabbrica, job_id)

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "pending"
    assert riga["lease_scade_il"] is None
    assert riga["tentativi"] == 1
    assert not await riaccoda_interrotto(fabbrica, job_id)


# --- Costo dei tentativi (S5-12): ogni chiamata pagata resta nel `risultato` -------------------


async def _tentativo(fabbrica: Fabbrica, adesso: datetime, spesa: str, chiudi) -> None:
    """Un'esecuzione come nel worker: presa, chiamate pagate, poi `chiudi(job)`."""
    job = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=adesso)
    assert job is not None
    with misura_esecuzione(lambda: adesso):
        segna_spesa(Decimal(spesa))
        await chiudi(job)


async def test_il_costo_dei_tentativi_si_somma_e_resta_alla_chiusura(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={})
    adesso = ADESSO
    for spesa in ("0.01", "0.02"):
        await _tentativo(
            fabbrica,
            adesso,
            spesa,
            lambda job, adesso=adesso: rimetti_in_coda(fabbrica, job, "Rete", adesso=adesso),
        )
        adesso += timedelta(hours=1)
    in_coda = await _job(fabbrica, job_id)
    assert in_coda["stato"] == "pending"
    assert in_coda["risultato"] == {
        "costo_tentativi_usd": "0.03",
        "pagato_il": "2026-12-04T11:00:00Z",
    }

    await _tentativo(
        fabbrica, adesso, "0.04", lambda job: completa(fabbrica, job, {"costo_usd": "0.04"})
    )

    risultato = (await _job(fabbrica, job_id))["risultato"]
    assert risultato["costo_usd"] == "0.04"
    assert risultato["costo_tentativi_usd"] == "0.03"
    assert risultato["pagato_il"] == "2026-12-04T12:00:00Z"


async def test_un_tentativo_senza_spesa_non_sposta_il_giorno_di_quella_gia_fatta(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={})
    domani = ADESSO + timedelta(days=1)
    await _tentativo(
        fabbrica, ADESSO, "0.01", lambda job: rimetti_in_coda(fabbrica, job, "Rete", adesso=ADESSO)
    )
    await _tentativo(
        fabbrica, domani, "0", lambda job: rimetti_in_coda(fabbrica, job, "Rete", adesso=domani)
    )
    await _tentativo(
        fabbrica,
        domani + timedelta(hours=1),
        "0",
        lambda job: fallisci(fabbrica, job, "Storage", risultato={"tentativi": 0}),
    )

    risultato = (await _job(fabbrica, job_id))["risultato"]
    assert risultato["costo_tentativi_usd"] == "0.01"
    assert risultato["pagato_il"] == "2026-12-04T10:00:00Z"
    assert risultato["tentativi"] == 0
    assert "costo_usd" not in risultato


async def test_il_terzo_tentativo_non_riuscito_chiude_col_costo_di_tutti(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={})
    for ora in range(3):
        adesso = ADESSO + timedelta(hours=ora)
        await _tentativo(
            fabbrica,
            adesso,
            "0.01",
            lambda job, adesso=adesso: rimetti_in_coda(fabbrica, job, "Rete", adesso=adesso),
        )

    riga = await _job(fabbrica, job_id)
    assert riga["stato"] == "failed"
    assert riga["risultato"]["costo_tentativi_usd"] == "0.03"


async def test_un_fallimento_senza_risultato_tiene_il_costo_delle_chiamate_riuscite(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    job_id = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload={})

    await _tentativo(fabbrica, ADESSO, "0.01", lambda job: fallisci(fabbrica, job, "ValueError"))

    risultato = (await _job(fabbrica, job_id))["risultato"]
    assert risultato["costo_usd"] == "0.01"
    assert risultato["pagato_il"] == "2026-12-04T10:00:00Z"


async def _blocca(fabbrica: Fabbrica, user_id: uuid.UUID, *, bloccato: bool = True) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE app_user SET bloccato_il = CASE WHEN :b THEN now() END WHERE id = :id"),
            {"b": bloccato, "id": user_id},
        )


async def test_i_lavori_di_un_conto_bloccato_restano_in_coda_fino_allo_sblocco(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    suo = await accoda(fabbrica, user_id=utente, tipo=ESTRAZIONE, payload=None)
    di_un_altro = await accoda(fabbrica, user_id=altro, tipo=ESTRAZIONE, payload=None)
    await _blocca(fabbrica, utente)

    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    assert preso is not None and preso.id == di_un_altro
    assert await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO) is None

    await _blocca(fabbrica, utente, bloccato=False)
    preso = await prendi_prossimo(fabbrica, [ESTRAZIONE], adesso=ADESSO)
    assert preso is not None and preso.id == suo


async def test_non_si_accoda_per_un_conto_bloccato_o_eliminato(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _blocca(fabbrica, utente)
    for user_id in (utente, uuid.uuid4()):
        with pytest.raises(ContoNonAttivo):
            await accoda(fabbrica, user_id=user_id, tipo=ESTRAZIONE, payload=None)
