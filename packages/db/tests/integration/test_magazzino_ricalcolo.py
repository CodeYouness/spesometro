"""Acquisti per gruppo e ricalcolo di `inventory_item` (ticket 03 di magazzino-lista).

Postgres usa e getta; gruppi, prodotti e scontrini sintetici inseriti direttamente
(`dati_magazzino`).
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_core.magazzino import Acquisto
from spesometro_db import create_engine, create_session_factory
from spesometro_db.guardrail import ControlloSpesa
from spesometro_db.magazzino import acquisti_dei_gruppi, ricalcola_magazzino
from spesometro_db.models import InventoryItem, ProductAlias
from spesometro_db.revisione import cambia_gruppo, rifiuta_abbinamento
from sqlalchemy import insert, literal_column, select, text
from sqlalchemy.exc import DBAPIError

from packages.db.tests.integration.dati_magazzino import (
    Fabbrica,
    acquisto,
    gruppo,
    prodotto,
    riga,
    scontrino,
    utente,
)

# Le correzioni qui non arrivano ai tetti: quelli li prova `test_riprova_offerte`.
CONTROLLO = ControlloSpesa(LIMITI_DEFAULT, datetime(2026, 11, 25, 12, 0, tzinfo=UTC))


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _acquisti(
    fabbrica: Fabbrica, user_id: uuid.UUID
) -> dict[uuid.UUID, tuple[Acquisto, ...]]:
    async with fabbrica() as session:
        return await acquisti_dei_gruppi(session, user_id=user_id)


async def test_gli_acquisti_sono_in_unita_base_del_gruppo(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9, 12)
    # A peso: la quantità della riga è in kg.
    banane = await gruppo(fabbrica, io, nome="banane", unita_base="kg", categoria="frutta")
    a_peso = await prodotto(
        fabbrica,
        io,
        banane,
        nome="Banane",
        unita_di_vendita="peso_variabile",
        dimensione_base=None,
        unita_base="kg",
    )
    await acquisto(fabbrica, io, a_peso, data_ora=giorno, quantita=Decimal("0.845"))
    # A confezione: pezzi × `dimensione_base`.
    latte = await gruppo(fabbrica, io)
    confezione = await prodotto(fabbrica, io, latte, dimensione_base=Decimal("0.5"))
    await acquisto(fabbrica, io, confezione, data_ora=giorno, quantita=Decimal("3"))
    # A pezzo senza formato, in un gruppo a pezzi: i pezzi.
    uova = await gruppo(fabbrica, io, nome="uova", unita_base="pezzo", categoria="uova")
    sfuso = await prodotto(fabbrica, io, uova, nome="Uovo", dimensione_base=None, unita_base=None)
    await acquisto(fabbrica, io, sfuso, data_ora=giorno, quantita=Decimal("6"))
    # A pezzo senza formato in un gruppo `kg`: non conta, il gruppo non ha acquisti.
    mele = await gruppo(fabbrica, io, nome="mele", unita_base="kg", categoria="frutta")
    senza_formato = await prodotto(
        fabbrica, io, mele, nome="Mele", dimensione_base=None, unita_base=None
    )
    await acquisto(fabbrica, io, senza_formato, data_ora=giorno, quantita=Decimal("2"))

    assert await _acquisti(fabbrica, io) == {
        banane: (Acquisto(date(2026, 11, 2), Decimal("0.845")),),
        latte: (Acquisto(date(2026, 11, 2), Decimal("1.5")),),
        uova: (Acquisto(date(2026, 11, 2), Decimal("6")),),
    }


async def test_non_contano_righe_da_abbinare_non_prodotto_senza_gruppo_o_di_altra_unita(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9, 12)
    latte = await gruppo(fabbrica, io)
    valido = await prodotto(fabbrica, io, latte)
    receipt_id = await scontrino(fabbrica, io, data_ora=giorno)
    await riga(fabbrica, io, receipt_id, valido, quantita=Decimal("2"))
    # Da abbinare e «non prodotto» (anche con un prodotto).
    await riga(fabbrica, io, receipt_id, None, testo_grezzo="LATTE ?")
    await riga(fabbrica, io, receipt_id, None, testo_grezzo="SHOPPER", non_prodotto=True)
    await riga(fabbrica, io, receipt_id, valido, testo_grezzo="CAUZIONE", non_prodotto=True)
    # Prodotto senza gruppo.
    orfano = await prodotto(fabbrica, io, None, nome="Orfano")
    await riga(fabbrica, io, receipt_id, orfano, testo_grezzo="ORFANO")
    # `unita_base` del prodotto diversa da quella del gruppo.
    in_kg = await prodotto(fabbrica, io, latte, nome="Latte in polvere", unita_base="kg")
    await riga(fabbrica, io, receipt_id, in_kg, testo_grezzo="LATTE POLVERE")

    assert await _acquisti(fabbrica, io) == {latte: (Acquisto(date(2026, 11, 2), Decimal("2")),)}


# Il giorno dei ricalcoli di questi test: prima di ogni fine stimata, nessun gruppo finito.
OGGI = date(2026, 11, 2)


async def _ricalcola(fabbrica: Fabbrica, user_id: uuid.UUID, *, oggi: date = OGGI) -> None:
    async with fabbrica() as session, session.begin():
        await ricalcola_magazzino(session, user_id=user_id, oggi=oggi)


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


async def test_due_scontrini_dello_stesso_giorno_sono_un_acquisto_e_tre_giorni_il_livello_1(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    latte = await gruppo(fabbrica, io)
    uht = await prodotto(fabbrica, io, latte)
    await acquisto(fabbrica, io, uht, data_ora=datetime(2026, 11, 1, 9), quantita=Decimal("2"))
    await acquisto(
        fabbrica, io, uht, data_ora=datetime(2026, 11, 8, 9), quantita=Decimal("1"), catena="lidl"
    )
    await acquisto(
        fabbrica, io, uht, data_ora=datetime(2026, 11, 8, 18), quantita=Decimal("1"), catena="coop"
    )
    await acquisto(fabbrica, io, uht, data_ora=datetime(2026, 11, 15, 9), quantita=Decimal("3"))

    assert await _acquisti(fabbrica, io) == {
        latte: (
            Acquisto(date(2026, 11, 1), Decimal("2")),
            Acquisto(date(2026, 11, 8), Decimal("2")),
            Acquisto(date(2026, 11, 15), Decimal("3")),
        )
    }
    await _ricalcola(fabbrica, io)

    voce = (await _inventario(fabbrica, io))[latte].InventoryItem
    assert (voce.livello, voce.livello_confidenza) == (1, "media")
    assert (voce.data_ultimo_acquisto, voce.quantita_ultimo_acquisto) == (
        date(2026, 11, 15),
        Decimal("3.000"),
    )
    # (2 + 2) L in 14 giorni, alla scala della colonna (4 decimali).
    assert voce.tasso_consumo == Decimal("0.2857")
    assert voce.durata_stimata_giorni is None
    assert (voce.probabilmente_finito, voce.scadenza_reale) == (False, None)


async def test_al_livello_0_la_durata_senza_tasso_e_nessuna_per_i_non_deperibili(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9, 12)
    latte = await gruppo(fabbrica, io, durata_tipica_giorni=7)
    await acquisto(fabbrica, io, await prodotto(fabbrica, io, latte), data_ora=giorno)
    pasta = await gruppo(
        fabbrica,
        io,
        nome="pasta",
        unita_base="kg",
        tipo_durata="non_deperibile",
        durata_tipica_giorni=None,
        categoria="pasta, riso e cereali",
    )
    spaghetti = await prodotto(
        fabbrica, io, pasta, nome="Spaghetti", dimensione_base=Decimal("0.5"), unita_base="kg"
    )
    await acquisto(fabbrica, io, spaghetti, data_ora=giorno, quantita=Decimal("2"))

    await _ricalcola(fabbrica, io)

    inventario = {g: r.InventoryItem for g, r in (await _inventario(fabbrica, io)).items()}
    assert {
        g: (
            v.livello,
            v.livello_confidenza,
            v.data_ultimo_acquisto,
            v.quantita_ultimo_acquisto,
            v.tasso_consumo,
            v.durata_stimata_giorni,
            v.probabilmente_finito,
            v.scadenza_reale,
        )
        for g, v in inventario.items()
    } == {
        latte: (0, "bassa", date(2026, 11, 2), Decimal("1.000"), None, 7, False, None),
        pasta: (0, "bassa", date(2026, 11, 2), Decimal("1.000"), None, None, False, None),
    }


async def test_rieseguire_il_ricalcolo_senza_cambi_non_modifica_nessuna_riga(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    # Livello 0.
    latte = await gruppo(fabbrica, io)
    await acquisto(
        fabbrica, io, await prodotto(fabbrica, io, latte), data_ora=datetime(2026, 11, 2, 9)
    )
    # Livello 1 con un tasso che va arrotondato: 1 kg in 9 giorni (almeno 7, difetto 5).
    banane = await gruppo(fabbrica, io, nome="banane", unita_base="kg", categoria="frutta")
    a_peso = await prodotto(
        fabbrica,
        io,
        banane,
        nome="Banane",
        unita_di_vendita="peso_variabile",
        dimensione_base=None,
        unita_base="kg",
    )
    await acquisto(fabbrica, io, a_peso, data_ora=datetime(2026, 11, 1, 9), quantita=Decimal("1"))
    await acquisto(
        fabbrica, io, a_peso, data_ora=datetime(2026, 11, 10, 9), quantita=Decimal("0.845")
    )
    # Livello 1 con quantità e tasso oltre la scala: 1,25 g ogni 30 giorni.
    sale = await gruppo(fabbrica, io, nome="sale", unita_base="kg", categoria="altro")
    pizzico = await prodotto(
        fabbrica, io, sale, nome="Sale", dimensione_base=Decimal("0.00125"), unita_base="kg"
    )
    await acquisto(fabbrica, io, pizzico, data_ora=datetime(2026, 10, 1, 9))
    await acquisto(fabbrica, io, pizzico, data_ora=datetime(2026, 10, 31, 9))

    await _ricalcola(fabbrica, io)
    prima = await _inventario(fabbrica, io)
    await _ricalcola(fabbrica, io)
    dopo = await _inventario(fabbrica, io)

    assert prima[banane].InventoryItem.tasso_consumo == Decimal("0.1111")
    # Un tasso positivo non diventa 0 arrotondando.
    assert prima[sale].InventoryItem.tasso_consumo == Decimal("0.0001")
    assert prima[sale].InventoryItem.quantita_ultimo_acquisto == Decimal("0.001")
    assert {g: r.xmin for g, r in dopo.items()} == {g: r.xmin for g, r in prima.items()}


async def test_il_gruppo_che_perde_tutte_le_righe_perde_la_sua_voce_e_quello_d_arrivo_la_guadagna(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9, 12)
    # Le righe tornano da abbinare: l'abbinamento è rifiutato.
    latte = await gruppo(fabbrica, io)
    uht = await prodotto(fabbrica, io, latte)
    await acquisto(fabbrica, io, uht, data_ora=giorno, testo_grezzo="LATTE UHT")
    async with fabbrica() as session, session.begin():
        alias_id = await session.scalar(
            insert(ProductAlias)
            .values(
                user_id=io,
                testo_grezzo="LATTE UHT",
                testo_normalizzato="latte uht",
                catena="lidl",
                product_id=uht,
                fonte="scontrino",
                stato="auto",
                confidenza=Decimal("0.800"),
            )
            .returning(ProductAlias.id)
        )
    # Il prodotto passa a un altro gruppo.
    yogurt = await gruppo(fabbrica, io, nome="yogurt", categoria="yogurt e dessert")
    dessert = await gruppo(fabbrica, io, nome="dessert", categoria="yogurt e dessert")
    bianco = await prodotto(fabbrica, io, yogurt, nome="Yogurt bianco")
    await acquisto(fabbrica, io, bianco, data_ora=giorno, testo_grezzo="YOGURT")
    await _ricalcola(fabbrica, io)
    assert set(await _inventario(fabbrica, io)) == {latte, yogurt}

    async with fabbrica() as session, session.begin():
        assert await rifiuta_abbinamento(session, user_id=io, alias_id=alias_id) is True
        assert await cambia_gruppo(
            session, user_id=io, product_id=bianco, group_id=dessert, controllo=CONTROLLO
        )
    await _ricalcola(fabbrica, io)

    assert set(await _inventario(fabbrica, io)) == {dessert}


async def test_gli_acquisti_e_il_magazzino_dell_altro_utente_restano_intatti(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9, 12)
    suo_latte = await gruppo(fabbrica, altro)
    suo_pane = await gruppo(
        fabbrica, altro, nome="pane", unita_base="pezzo", categoria="pane fresco"
    )
    await acquisto(fabbrica, altro, await prodotto(fabbrica, altro, suo_latte), data_ora=giorno)
    pagnotta = await prodotto(fabbrica, altro, suo_pane, dimensione_base=None, unita_base=None)
    await acquisto(fabbrica, altro, pagnotta, data_ora=giorno, testo_grezzo="PANE")
    await _ricalcola(fabbrica, altro)
    suo_prima = await _inventario(fabbrica, altro)

    # Io senza acquisti, poi con un gruppo mio: l'altro non compare e non cambia.
    await _ricalcola(fabbrica, io)
    assert await _inventario(fabbrica, io) == {}
    mio_latte = await gruppo(fabbrica, io)
    await acquisto(fabbrica, io, await prodotto(fabbrica, io, mio_latte), data_ora=giorno)
    await _ricalcola(fabbrica, io)

    assert set(await _acquisti(fabbrica, io)) == {mio_latte}
    assert set(await _inventario(fabbrica, io)) == {mio_latte}
    suo_dopo = await _inventario(fabbrica, altro)
    assert set(suo_dopo) == {suo_latte, suo_pane}
    assert {g: r.xmin for g, r in suo_dopo.items()} == {g: r.xmin for g, r in suo_prima.items()}


async def test_un_reso_il_giorno_dopo_non_e_un_acquisto_ne_l_ultimo_acquisto(
    fabbrica: Fabbrica,
) -> None:
    # Revisione, difetto 2: il reso è una riga con quantità positiva e prezzo negativo,
    # abbinata come un prodotto. Non conta: un solo acquisto, livello 0, data dell'acquisto.
    io = await utente(fabbrica)
    latte = await gruppo(fabbrica, io)
    uht = await prodotto(fabbrica, io, latte)
    await acquisto(fabbrica, io, uht, data_ora=datetime(2026, 11, 1, 9))
    reso = await scontrino(fabbrica, io, data_ora=datetime(2026, 11, 2, 9))
    await riga(fabbrica, io, reso, uht, testo_grezzo="RESO LATTE UHT", prezzo=Decimal("-1.00"))

    assert await _acquisti(fabbrica, io) == {latte: (Acquisto(date(2026, 11, 1), Decimal(1)),)}
    await _ricalcola(fabbrica, io)
    voce = (await _inventario(fabbrica, io))[latte].InventoryItem
    assert (voce.livello, voce.data_ultimo_acquisto) == (0, date(2026, 11, 1))


async def test_un_reso_nello_stesso_scontrino_non_raddoppia_la_quantita(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    latte = await gruppo(fabbrica, io)
    uht = await prodotto(fabbrica, io, latte)
    receipt_id = await scontrino(fabbrica, io, data_ora=datetime(2026, 11, 1, 9))
    await riga(fabbrica, io, receipt_id, uht, quantita=Decimal("2"))
    await riga(fabbrica, io, receipt_id, uht, testo_grezzo="RESO", prezzo=Decimal("-1.00"))

    assert await _acquisti(fabbrica, io) == {latte: (Acquisto(date(2026, 11, 1), Decimal(2)),)}


async def test_il_ricalcolo_aspetta_quello_dello_stesso_utente_ancora_aperto(
    fabbrica: Fabbrica,
) -> None:
    # Revisione, difetto 3: due ricalcoli concorrenti dello stesso utente. Il primo tiene la
    # transazione aperta; il secondo non procede finché il primo non chiude (lock di 200 ms per
    # dimostrarlo senza aspettare). Un altro utente non aspetta. Il magazzino è già allineato:
    # nessuno dei due scrive, quindi nessun lock di riga li mette in fila al posto del lock.
    io, altro = await utente(fabbrica), await utente(fabbrica)
    for user_id in (io, altro):
        latte = await gruppo(fabbrica, user_id)
        uht = await prodotto(fabbrica, user_id, latte)
        await acquisto(fabbrica, user_id, uht, data_ora=datetime(2026, 11, 1, 9))
        await _ricalcola(fabbrica, user_id)

    async with fabbrica() as primo, primo.begin():
        await ricalcola_magazzino(primo, user_id=io, oggi=OGGI)
        async with fabbrica() as secondo:
            with pytest.raises(DBAPIError) as errore:
                async with secondo.begin():
                    await secondo.execute(text("SET LOCAL lock_timeout = '200ms'"))
                    await ricalcola_magazzino(secondo, user_id=io, oggi=OGGI)
            assert errore.value.orig is not None
            assert getattr(errore.value.orig, "sqlstate", None) == "55P03"  # lock_not_available
        async with fabbrica() as dell_altro, dell_altro.begin():
            await dell_altro.execute(text("SET LOCAL lock_timeout = '200ms'"))
            await ricalcola_magazzino(dell_altro, user_id=altro, oggi=OGGI)

    # Chiusa la prima transazione, il secondo ricalcolo procede.
    async with fabbrica() as secondo, secondo.begin():
        await secondo.execute(text("SET LOCAL lock_timeout = '200ms'"))
        await ricalcola_magazzino(secondo, user_id=io, oggi=OGGI)


async def test_acquisti_a_meno_di_7_giorni_scrivono_il_livello_0_con_la_somma(
    fabbrica: Fabbrica,
) -> None:
    # Revisione, difetto 5: 9 L di acqua sabato 21/11 e 9 L domenica 22/11 non sono 9 L al
    # giorno: livello 0, ultimo acquisto domenica con 18 L; `non_deperibile`, nessuna durata.
    io = await utente(fabbrica)
    acqua = await gruppo(
        fabbrica,
        io,
        nome="acqua",
        tipo_durata="non_deperibile",
        durata_tipica_giorni=None,
        categoria="acqua e bibite",
    )
    casse = await prodotto(fabbrica, io, acqua, nome="Acqua 6 × 1,5 L", dimensione_base=Decimal(9))
    for giorno in (21, 22):
        await acquisto(fabbrica, io, casse, data_ora=datetime(2026, 11, giorno, 9))

    await _ricalcola(fabbrica, io)

    voce = (await _inventario(fabbrica, io))[acqua].InventoryItem
    assert (
        voce.livello,
        voce.livello_confidenza,
        voce.data_ultimo_acquisto,
        voce.quantita_ultimo_acquisto,
        voce.tasso_consumo,
        voce.durata_stimata_giorni,
    ) == (0, "bassa", date(2026, 11, 22), Decimal("18.000"), None, None)
