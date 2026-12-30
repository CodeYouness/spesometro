"""I guasti che la sentinella legge dal database (ADR 0040), su Postgres usa e getta."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from spesometro_core.chat import MESSAGGIO_TRONCATA
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_db import create_engine, create_session_factory
from spesometro_db.chat import apri_conversazione
from spesometro_db.eliminazione import blocca, sblocca
from spesometro_db.models import ChatMessage, Job, User
from spesometro_db.sentinella import guasti_del_database, spazio_mb
from sqlalchemy import func, insert, select, update

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente

# Le 13 in Italia: il ricalcolo notturno di oggi deve già esserci.
ADESSO = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
SETTE_GIORNI_FA = ADESSO - timedelta(days=6, hours=20)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def user_id(fabbrica: Fabbrica) -> uuid.UUID:
    """Un utente col ricalcolo di oggi fatto: da solo non è un guasto."""
    user_id = await utente(fabbrica)
    await _job(
        fabbrica,
        user_id,
        tipo="ricalcolo_magazzino",
        stato="done",
        payload={"giorno": "2026-12-25"},
    )
    return user_id


async def _job(fabbrica: Fabbrica, user_id: uuid.UUID, **valori) -> None:
    valori = {"tipo": "matching_scontrino", "payload": {}, "creato_il": ADESSO} | valori
    async with fabbrica() as session, session.begin():
        await session.execute(insert(Job).values(user_id=user_id, **valori))


async def _chiavi(fabbrica: Fabbrica, adesso: datetime = ADESSO) -> list[str]:
    async with fabbrica() as session:
        guasti = await guasti_del_database(
            session, adesso=adesso, allarme=LIMITI_DEFAULT.allarme_globale_usd
        )
        return [g.chiave for g in guasti]


async def test_tutto_a_posto(fabbrica, user_id):
    await _job(fabbrica, user_id, stato="pending", creato_il=ADESSO - timedelta(minutes=50))
    assert await _chiavi(fabbrica) == []


async def test_lo_scontrino_col_modello_scaduto(fabbrica, user_id):
    """Il caso del 18/12: il matching finisce i tentativi e nessuno se ne accorge."""
    payload = {"receipt_id": str(uuid.uuid4())}
    for ore in (0, 1):
        await _job(
            fabbrica,
            user_id,
            stato="failed",
            errore="APITimeoutError",
            payload=payload,
            creato_il=SETTE_GIORNI_FA + timedelta(hours=ore),
        )
    assert await _chiavi(fabbrica) == ["fallito:matching_scontrino:APITimeoutError:2026-12-18"]
    # Una riprova riuscita lo chiude.
    await _job(fabbrica, user_id, stato="done", payload=payload | {"righe": 3})
    assert await _chiavi(fabbrica) == []


async def test_file_illeggibile_e_falliti_vecchi_non_sono_guasti(fabbrica, user_id):
    await _job(fabbrica, user_id, stato="failed", errore="ErrorePdf: illeggibile")
    await _job(fabbrica, user_id, stato="failed", errore="X", creato_il=ADESSO - timedelta(days=8))
    assert await _chiavi(fabbrica) == []


async def test_lavori_fermi(fabbrica, user_id):
    await _job(fabbrica, user_id, stato="pending", creato_il=ADESSO - timedelta(hours=3))
    await _job(
        fabbrica,
        user_id,
        tipo="matching_volantino",
        stato="running",
        lease_scade_il=ADESSO - timedelta(hours=1),
    )
    assert await _chiavi(fabbrica) == ["fermo:matching_scontrino", "fermo:matching_volantino"]


async def test_i_lavori_di_un_conto_bloccato_aspettano_senza_essere_un_guasto(fabbrica, user_id):
    bloccato = await utente(fabbrica)
    await _job(fabbrica, bloccato, stato="pending", creato_il=ADESSO - timedelta(hours=3))
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(User).where(User.id == bloccato).values(bloccato_il=func.now())
        )
    assert await _chiavi(fabbrica) == []


async def test_i_lavori_chiusi_da_un_blocco_non_sono_un_guasto(fabbrica, user_id):
    bloccato = await utente(fabbrica)
    await _job(fabbrica, bloccato, stato="pending")
    await blocca(fabbrica, bloccato, adesso=ADESSO)
    await sblocca(fabbrica, bloccato)
    assert await _chiavi(fabbrica) == []


async def test_ricalcolo_notturno_mancante_solo_dopo_le_cinque(fabbrica, user_id):
    domani = datetime(2026, 12, 26, 3, 59, tzinfo=UTC)  # le 4:59 in Italia
    assert await _chiavi(fabbrica, domani) == []
    assert await _chiavi(fabbrica, domani + timedelta(minutes=1)) == ["notturno:2026-12-26"]


async def test_spesa_oltre_l_ottanta_per_cento(fabbrica, user_id):
    await _job(fabbrica, user_id, stato="done", risultato={"costo_usd": "3.99"})
    assert await _chiavi(fabbrica) == []
    await _job(fabbrica, user_id, stato="done", risultato={"costo_usd": "0.01"})
    assert await _chiavi(fabbrica) == ["spesa:2026-12-25"]


async def test_due_errori_della_chat_nel_giorno(fabbrica, user_id):
    async def errore(testo="testo sintetico"):
        async with fabbrica() as session, session.begin():
            conversazione = await apri_conversazione(session, user_id=user_id)
            await session.execute(
                insert(ChatMessage).values(
                    user_id=user_id,
                    conversation_id=conversazione,
                    ruolo="assistente",
                    testo=testo,
                    errore=True,
                    creato_il=ADESSO,
                )
            )

    await errore()
    # Una risposta troncata l'utente la vede già spiegata: non è un guasto del servizio.
    await errore(MESSAGGIO_TRONCATA)
    assert await _chiavi(fabbrica) == []
    await errore()
    assert await _chiavi(fabbrica) == ["chat:2026-12-25"]


async def test_sopra_l_allarme_una_chiave_sola_e_l_attesa_non_e_un_guasto(fabbrica, user_id):
    await _job(fabbrica, user_id, stato="done", risultato={"costo_usd": "5.00"})
    tre_ore_fa = ADESSO - timedelta(hours=3)
    await _job(fabbrica, user_id, stato="pending", creato_il=tre_ore_fa)
    assert await _chiavi(fabbrica) == ["allarme:2026-12-25"]
    # Il ricalcolo non aspetta l'allarme: fermo resta un guasto.
    await _job(fabbrica, user_id, tipo="ricalcolo_magazzino", stato="pending", creato_il=tre_ore_fa)
    assert await _chiavi(fabbrica) == ["fermo:ricalcolo_magazzino", "allarme:2026-12-25"]


async def test_sopra_l_allarme_un_lavoro_interrotto_resta_un_guasto(fabbrica, user_id):
    await _job(fabbrica, user_id, stato="done", risultato={"costo_usd": "5.00"})
    await _job(fabbrica, user_id, stato="pending", creato_il=ADESSO - timedelta(hours=3))
    await _job(
        fabbrica,
        user_id,
        tipo="matching_volantino",
        stato="running",
        lease_scade_il=ADESSO - timedelta(hours=1),
    )
    assert await _chiavi(fabbrica) == ["fermo:matching_volantino", "allarme:2026-12-25"]


SERA = datetime(2026, 12, 25, 20, 0, tzinfo=UTC)
NOTTE = datetime(2026, 12, 26, 2, 30, tzinfo=UTC)  # le 3:30 in Italia, il giorno dopo


async def _coda_dalla_sera_dell_allarme(fabbrica: Fabbrica, user_id: uuid.UUID) -> None:
    await _job(fabbrica, user_id, stato="done", risultato={"costo_usd": "5.00"}, creato_il=SERA)
    for tipo in ("matching_scontrino", "matching_volantino", "estrazione_pagina_volantino"):
        await _job(fabbrica, user_id, tipo=tipo, stato="pending", creato_il=SERA)


def _pagato(quando: datetime) -> dict[str, str]:
    return {"costo_usd": "0.01", "pagato_il": quando.strftime("%Y-%m-%dT%H:%M:%SZ")}


@pytest.mark.parametrize(
    "in_moto",
    [
        {"stato": "done", "risultato": _pagato(NOTTE - timedelta(minutes=119))},
        {"stato": "running", "lease_scade_il": NOTTE + timedelta(minutes=4)},
    ],
    ids=["chiuso_da_poco", "in_esecuzione"],
)
async def test_il_giorno_dopo_l_allarme_una_coda_lunga_che_avanza_non_e_un_guasto(
    fabbrica, user_id, in_moto
):
    await _coda_dalla_sera_dell_allarme(fabbrica, user_id)
    await _job(fabbrica, user_id, tipo="estrazione_pagina_volantino", creato_il=SERA, **in_moto)
    assert await _chiavi(fabbrica, NOTTE) == []


async def test_dopo_un_giorno_sopra_l_allarme_la_coda_che_non_riparte_e_un_guasto(
    fabbrica, user_id
):
    await _coda_dalla_sera_dell_allarme(fabbrica, user_id)
    # Né un lavoro chiuso prima della soglia né il ricalcolo dicono che la coda avanza.
    await _job(
        fabbrica,
        user_id,
        stato="done",
        creato_il=SERA,
        risultato=_pagato(NOTTE - timedelta(minutes=121)),
    )
    await _job(fabbrica, user_id, tipo="ricalcolo_magazzino", stato="done", creato_il=NOTTE)
    assert await _chiavi(fabbrica, NOTTE) == [
        "fermo:estrazione_pagina_volantino",
        "fermo:matching_scontrino",
        "fermo:matching_volantino",
    ]


async def test_lo_spazio_e_la_somma_dei_database_leggibili(fabbrica):
    async with fabbrica() as session:
        nostro = await session.scalar(select(func.pg_database_size(func.current_database())))
        assert await spazio_mb(session) > nostro // (1024 * 1024)
