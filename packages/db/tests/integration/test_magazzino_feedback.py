"""Ricalcolo con feedback, scadenza e «probabilmente finito»; scritture dell'utente; lista senza i
gruppi esclusi (ticket 03 di magazzino-completo, ADR 0029).

Postgres usa e getta, due utenti; gruppi, prodotti e scontrini sintetici inseriti direttamente
(`dati_magazzino`).
"""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import LivelloConfidenza, TipoFeedback
from spesometro_db import create_engine, create_session_factory
from spesometro_db.lista import leggi_dati_per_la_lista
from spesometro_db.magazzino import (
    EsitoScadenza,
    VoceMagazzino,
    annulla_feedback,
    imposta_scadenza,
    non_lo_compro_piu,
    registra_feedback,
    ricalcola_magazzino,
    segna_feedback,
    voci_magazzino,
)
from spesometro_db.models import InventoryFeedback, InventoryItem, ProductGroup
from sqlalchemy import literal_column, select

from packages.db.tests.integration.dati_magazzino import (
    Fabbrica,
    acquisto,
    gruppo,
    prodotto,
    utente,
)

NE_HO_ANCORA, FINITO = TipoFeedback.NE_HO_ANCORA, TipoFeedback.FINITO


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _ricalcola(fabbrica: Fabbrica, user_id: uuid.UUID, oggi: date) -> None:
    async with fabbrica() as session, session.begin():
        await ricalcola_magazzino(session, user_id=user_id, oggi=oggi)


async def _feedback(
    fabbrica: Fabbrica, user_id: uuid.UUID, group_id: uuid.UUID, tipo: TipoFeedback, oggi: date
) -> bool:
    async with fabbrica() as session, session.begin():
        return await segna_feedback(
            session, user_id=user_id, group_id=group_id, tipo=tipo, oggi=oggi
        )


async def _scadenza(
    fabbrica: Fabbrica, user_id: uuid.UUID, group_id: uuid.UUID, scadenza: date | None
) -> EsitoScadenza:
    async with fabbrica() as session, session.begin():
        return await imposta_scadenza(
            session, user_id=user_id, group_id=group_id, scadenza=scadenza
        )


async def _inventario(fabbrica: Fabbrica, user_id: uuid.UUID) -> dict[uuid.UUID, Any]:
    """Le righe di `inventory_item` dell'utente per gruppo, con lo `xmin` (cambia a ogni
    UPDATE)."""
    async with fabbrica() as session:
        righe = await session.execute(
            select(InventoryItem, literal_column("inventory_item.xmin::text").label("xmin")).where(
                InventoryItem.user_id == user_id
            )
        )
        return {r.InventoryItem.group_id: r for r in righe}


async def _voci(fabbrica: Fabbrica, user_id: uuid.UUID) -> dict[uuid.UUID, VoceMagazzino]:
    async with fabbrica() as session:
        return {v.group_id: v for v in await voci_magazzino(session, user_id=user_id)}


async def _latte(fabbrica: Fabbrica, user_id: uuid.UUID) -> uuid.UUID:
    """Latte comprato l'1/11 e l'8/11, 2 L ogni volta: livello 1, 2/7 L al giorno."""
    latte = await gruppo(fabbrica, user_id)
    uht = await prodotto(fabbrica, user_id, latte)
    for giorno in (1, 8):
        await acquisto(
            fabbrica, user_id, uht, data_ora=datetime(2026, 11, giorno, 9), quantita=Decimal(2)
        )
    return latte


async def _carne(fabbrica: Fabbrica, user_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Un gruppo `scadenza_reale` a peso, senza acquisti: (gruppo, prodotto)."""
    carne = await gruppo(
        fabbrica,
        user_id,
        nome="petto di pollo",
        unita_base="kg",
        tipo_durata="scadenza_reale",
        durata_tipica_giorni=None,
        categoria="carne",
    )
    fettine = await prodotto(
        fabbrica,
        user_id,
        carne,
        nome="Petto di pollo",
        unita_di_vendita="peso_variabile",
        dimensione_base=None,
        unita_base="kg",
    )
    return carne, fettine


async def test_il_ricalcolo_legge_i_feedback_e_scrive_livello_tasso_e_date_del_lotto(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    mio, suo = await _latte(fabbrica, io), await _latte(fabbrica, altro)
    await _ricalcola(fabbrica, altro, date(2026, 11, 12))
    suo_prima = await _inventario(fabbrica, altro)

    # «È finito» il 12/11: osservato 2 L in 4 giorni; livello 1, 0,3 × 0,5 + 0,7 × 2/7 = 0,35.
    assert await _feedback(fabbrica, io, mio, FINITO, date(2026, 11, 12)) is True
    await _ricalcola(fabbrica, io, date(2026, 11, 12))
    voce = (await _inventario(fabbrica, io))[mio].InventoryItem
    assert (voce.livello, voce.livello_confidenza, voce.tasso_consumo) == (
        1,
        "media",
        Decimal("0.3500"),
    )
    assert (voce.finito_il, voce.in_casa_fino_al, voce.probabilmente_finito) == (
        date(2026, 11, 12),
        None,
        True,
    )

    # «Ne ho ancora» il 13/11: 2 feedback, livello 2; osservato 2 / (5 + 7) L al giorno, media
    # esponenziale 0,3 × 1/6 + 0,7 × 0,35 = 0,295. In casa fino al 20/11 escluso.
    assert await _feedback(fabbrica, io, mio, NE_HO_ANCORA, date(2026, 11, 13)) is True
    await _ricalcola(fabbrica, io, date(2026, 11, 13))
    voce = (await _inventario(fabbrica, io))[mio].InventoryItem
    assert (voce.livello, voce.livello_confidenza, voce.tasso_consumo) == (
        2,
        "alta",
        Decimal("0.2950"),
    )
    assert (voce.finito_il, voce.in_casa_fino_al, voce.probabilmente_finito) == (
        None,
        date(2026, 11, 20),
        False,
    )

    # Il magazzino dell'altro utente non cambia: i miei feedback non sono suoi.
    suo_dopo = await _inventario(fabbrica, altro)
    assert suo_dopo[suo].xmin == suo_prima[suo].xmin
    assert suo_dopo[suo].InventoryItem.livello == 1
    assert suo_dopo[suo].InventoryItem.tasso_consumo == Decimal("0.2857")


async def test_probabilmente_finito_segue_oggi_e_il_ricalcolo_e_idempotente(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    latte = await _latte(fabbrica, io)
    await _feedback(fabbrica, io, latte, NE_HO_ANCORA, date(2026, 11, 10))

    # Livello 1, 0,3 × 2/9 + 0,7 × 2/7: in casa fino al 17/11 escluso, poi finito.
    await _ricalcola(fabbrica, io, date(2026, 11, 16))
    prima = await _inventario(fabbrica, io)
    assert prima[latte].InventoryItem.probabilmente_finito is False
    assert prima[latte].InventoryItem.in_casa_fino_al == date(2026, 11, 17)

    # Stesso giorno, nessun cambio: nessuna scrittura.
    await _ricalcola(fabbrica, io, date(2026, 11, 16))
    assert (await _inventario(fabbrica, io))[latte].xmin == prima[latte].xmin

    # Il giorno dopo cambia solo «probabilmente finito».
    await _ricalcola(fabbrica, io, date(2026, 11, 17))
    dopo = await _inventario(fabbrica, io)
    assert dopo[latte].InventoryItem.probabilmente_finito is True
    assert dopo[latte].xmin != prima[latte].xmin
    await _ricalcola(fabbrica, io, date(2026, 11, 17))
    assert (await _inventario(fabbrica, io))[latte].xmin == dopo[latte].xmin


async def test_la_scadenza_resta_per_l_ultimo_acquisto_e_si_azzera_al_prossimo(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    carne, pollo = await _carne(fabbrica, io)
    await acquisto(fabbrica, io, pollo, data_ora=datetime(2026, 11, 1, 9), quantita=Decimal("0.5"))
    await _ricalcola(fabbrica, io, date(2026, 11, 1))
    assert (await _inventario(fabbrica, io))[carne].InventoryItem.durata_stimata_giorni == 3

    # Scade il 5/11: al livello 0 dura 5 giorni, finito dal 6/11.
    assert await _scadenza(fabbrica, io, carne, date(2026, 11, 5)) is EsitoScadenza.SALVATA
    await _ricalcola(fabbrica, io, date(2026, 11, 5))
    voce = (await _inventario(fabbrica, io))[carne]
    assert (
        voce.InventoryItem.scadenza_reale,
        voce.InventoryItem.durata_stimata_giorni,
        voce.InventoryItem.probabilmente_finito,
    ) == (date(2026, 11, 5), 5, False)
    assert (await _voci(fabbrica, io))[carne].stima.scadenza_reale == date(2026, 11, 5)

    # Rieseguito senza cambi non scrive; il giorno dopo la scadenza è finito, scadenza intatta.
    await _ricalcola(fabbrica, io, date(2026, 11, 5))
    assert (await _inventario(fabbrica, io))[carne].xmin == voce.xmin
    await _ricalcola(fabbrica, io, date(2026, 11, 6))
    voce = (await _inventario(fabbrica, io))[carne].InventoryItem
    assert (voce.scadenza_reale, voce.probabilmente_finito) == (date(2026, 11, 5), True)

    # Un nuovo acquisto: la scadenza era della confezione vecchia.
    await acquisto(fabbrica, io, pollo, data_ora=datetime(2026, 11, 8, 9), quantita=Decimal("0.5"))
    await _ricalcola(fabbrica, io, date(2026, 11, 8))
    voce = (await _inventario(fabbrica, io))[carne].InventoryItem
    assert (voce.data_ultimo_acquisto, voce.scadenza_reale) == (date(2026, 11, 8), None)
    assert (voce.livello, voce.probabilmente_finito) == (1, False)


async def test_imposta_scadenza_rifiuta_gruppi_e_date_che_non_vanno(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    carne, pollo = await _carne(fabbrica, io)
    senza_acquisti, _ = await _carne(fabbrica, io)
    latte = await _latte(fabbrica, io)
    sua_carne, suo_pollo = await _carne(fabbrica, altro)
    for user_id, prodotto_id in ((io, pollo), (altro, suo_pollo)):
        await acquisto(fabbrica, user_id, prodotto_id, data_ora=datetime(2026, 11, 3, 9))
        await _ricalcola(fabbrica, user_id, date(2026, 11, 3))

    assert await _scadenza(fabbrica, io, carne, date(2026, 11, 2)) is (
        EsitoScadenza.PRIMA_DELL_ACQUISTO
    )
    assert await _scadenza(fabbrica, io, latte, date(2026, 11, 20)) is (
        EsitoScadenza.NON_A_SCADENZA
    )
    assert await _scadenza(fabbrica, io, senza_acquisti, date(2026, 11, 5)) is (
        EsitoScadenza.SENZA_ACQUISTI
    )
    assert await _scadenza(fabbrica, io, sua_carne, date(2026, 11, 5)) is (
        EsitoScadenza.GRUPPO_SCONOSCIUTO
    )
    assert await _scadenza(fabbrica, io, uuid.uuid4(), date(2026, 11, 5)) is (
        EsitoScadenza.GRUPPO_SCONOSCIUTO
    )
    assert (await _inventario(fabbrica, io))[carne].InventoryItem.scadenza_reale is None
    assert (await _inventario(fabbrica, altro))[sua_carne].InventoryItem.scadenza_reale is None

    # Lo stesso giorno dell'acquisto va bene; `None` la toglie.
    assert await _scadenza(fabbrica, io, carne, date(2026, 11, 3)) is EsitoScadenza.SALVATA
    assert (await _inventario(fabbrica, io))[carne].InventoryItem.scadenza_reale == date(
        2026, 11, 3
    )
    assert await _scadenza(fabbrica, io, carne, None) is EsitoScadenza.SALVATA
    assert (await _inventario(fabbrica, io))[carne].InventoryItem.scadenza_reale is None


async def test_feedback_e_non_lo_compro_piu_solo_sui_gruppi_dell_utente(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    suo = await _latte(fabbrica, altro)

    assert await _feedback(fabbrica, io, suo, FINITO, date(2026, 11, 12)) is False
    assert await _feedback(fabbrica, io, uuid.uuid4(), FINITO, date(2026, 11, 12)) is False
    async with fabbrica() as session, session.begin():
        assert (
            await non_lo_compro_piu(session, user_id=io, group_id=suo, oggi=date(2026, 11, 12))
            is False
        )

    async with fabbrica() as session:
        assert (await session.execute(select(InventoryFeedback))).first() is None
        assert (
            await session.scalar(
                select(ProductGroup.non_lo_compro_piu_dal).where(ProductGroup.id == suo)
            )
            is None
        )


async def test_voci_magazzino_coi_feedback_e_non_lo_compri_piu(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    latte = await _latte(fabbrica, io)
    # Un feedback prima di ogni acquisto non conta.
    await _feedback(fabbrica, io, latte, FINITO, date(2026, 10, 30))
    await _ricalcola(fabbrica, io, date(2026, 11, 8))
    voce = (await _voci(fabbrica, io))[latte]
    assert (voce.numero_feedback, voce.prossimo_e_il_secondo, voce.non_lo_compri_piu) == (
        0,
        False,
        False,
    )

    await _feedback(fabbrica, io, latte, NE_HO_ANCORA, date(2026, 11, 10))
    await _ricalcola(fabbrica, io, date(2026, 11, 10))
    voce = (await _voci(fabbrica, io))[latte]
    assert (voce.numero_feedback, voce.prossimo_e_il_secondo) == (1, True)
    assert voce.stima.livello_confidenza is LivelloConfidenza.MEDIA
    assert (voce.stima.finito_il, voce.stima.in_casa_fino_al) == (None, date(2026, 11, 17))

    async with fabbrica() as session, session.begin():
        assert await non_lo_compro_piu(session, user_id=io, group_id=latte, oggi=date(2026, 11, 10))
    assert (await _voci(fabbrica, io))[latte].non_lo_compri_piu is True

    # «È finito» dopo: il prossimo «Ne ho ancora» non è più il secondo di seguito.
    await _feedback(fabbrica, io, latte, FINITO, date(2026, 11, 11))
    await _ricalcola(fabbrica, io, date(2026, 11, 11))
    voce = (await _voci(fabbrica, io))[latte]
    assert (voce.numero_feedback, voce.prossimo_e_il_secondo) == (2, False)
    assert (voce.stima.livello, voce.stima.finito_il, voce.stima.in_casa_fino_al) == (
        2,
        date(2026, 11, 11),
        None,
    )


async def _in_lista(fabbrica: Fabbrica, user_id: uuid.UUID, oggi: date) -> dict[uuid.UUID, Any]:
    """I gruppi che la lista considera (in lista o candidati alla scorta extra), con la
    quantità da comprare."""
    await _ricalcola(fabbrica, user_id, oggi)
    async with fabbrica() as session:
        voci = await voci_magazzino(session, user_id=user_id)
    dati = await leggi_dati_per_la_lista(fabbrica, user_id=user_id, voci=voci, oggi=oggi)
    return {g.group_id: g.quantita for g in dati.gruppi}


async def test_la_lista_salta_non_lo_compro_piu_finche_non_lo_ricompri(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    latte, suo = await _latte(fabbrica, io), await _latte(fabbrica, altro)
    oggi = date(2026, 11, 20)  # 2 L a 2/7 al giorno dall'8/11: finito, in lista
    assert (await _in_lista(fabbrica, io, oggi))[latte] > 0

    async with fabbrica() as session, session.begin():
        assert await non_lo_compro_piu(session, user_id=io, group_id=latte, oggi=oggi)
    assert latte not in await _in_lista(fabbrica, io, oggi)
    # Il gruppo dell'altro utente resta in lista.
    assert (await _in_lista(fabbrica, altro, oggi))[suo] > 0

    # Un acquisto lo stesso giorno della scelta non basta; uno dopo lo fa tornare.
    uht = await prodotto(fabbrica, io, latte, nome="Latte UHT 1 L bis")
    await acquisto(fabbrica, io, uht, data_ora=datetime(2026, 11, 20, 18), quantita=Decimal(2))
    assert latte not in await _in_lista(fabbrica, io, date(2026, 11, 20))
    await acquisto(fabbrica, io, uht, data_ora=datetime(2026, 11, 21, 18), quantita=Decimal(2))
    assert latte in await _in_lista(fabbrica, io, date(2026, 12, 10))


async def test_la_lista_salta_il_gruppo_dopo_ne_ho_ancora_per_una_settimana(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    latte = await _latte(fabbrica, io)
    await _feedback(fabbrica, io, latte, NE_HO_ANCORA, date(2026, 11, 20))

    assert latte not in await _in_lista(fabbrica, io, date(2026, 11, 26))
    assert (await _in_lista(fabbrica, io, date(2026, 11, 27)))[latte] > 0


async def test_annulla_feedback_cancella_solo_il_feedback_dell_utente(fabbrica: Fabbrica) -> None:
    """Rifiniture 09b: «Annulla» dopo «È finito» cancella per id, solo se il feedback è suo."""
    io, altro = await utente(fabbrica), await utente(fabbrica)
    mio = await gruppo(fabbrica, io)
    async with fabbrica() as session, session.begin():
        feedback_id = await registra_feedback(
            session, user_id=io, group_id=mio, tipo=FINITO, oggi=date(2026, 11, 12)
        )
    assert feedback_id is not None

    async with fabbrica() as session, session.begin():
        assert await annulla_feedback(session, user_id=altro, feedback_id=feedback_id) is False
    async with fabbrica() as session, session.begin():
        assert await annulla_feedback(session, user_id=io, feedback_id=feedback_id) is True
    async with fabbrica() as session:
        assert (await session.execute(select(InventoryFeedback))).all() == []
    async with fabbrica() as session, session.begin():
        assert await annulla_feedback(session, user_id=io, feedback_id=feedback_id) is False
