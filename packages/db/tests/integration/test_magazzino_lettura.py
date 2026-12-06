"""Lettura del magazzino per le pagine: stima, ultimo acquisto e «non rivisto» (ticket 04 di
magazzino-lista).

Postgres usa e getta; gruppi, prodotti e scontrini sintetici inseriti direttamente
(`dati_magazzino`).
"""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal

import pytest
from spesometro_core import Catena, LivelloConfidenza, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.magazzino import (
    Scorta,
    StatoScorta,
    Stima,
    arrotonda_quantita,
    da_comprare,
    scorta,
)
from spesometro_db import create_engine, create_session_factory
from spesometro_db.magazzino import (
    UltimoAcquisto,
    VoceMagazzino,
    ricalcola_magazzino,
    voci_magazzino,
)
from spesometro_db.models import ReceiptLine
from spesometro_db.revisione import conferma_prodotto
from sqlalchemy import event, update

from packages.db.tests.integration.dati_magazzino import (
    Fabbrica,
    acquisto,
    formato_originale,
    gruppo,
    prodotto,
    riga,
    scontrino,
    utente,
)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _ricalcola(
    fabbrica: Fabbrica, user_id: uuid.UUID, *, oggi: date = date(2026, 11, 25)
) -> None:
    async with fabbrica() as session, session.begin():
        await ricalcola_magazzino(session, user_id=user_id, oggi=oggi)


async def _voci(fabbrica: Fabbrica, user_id: uuid.UUID) -> dict[uuid.UUID, VoceMagazzino]:
    async with fabbrica() as session:
        return {v.group_id: v for v in await voci_magazzino(session, user_id=user_id)}


async def test_l_ultimo_acquisto_e_dello_scontrino_piu_tardo_e_del_prodotto_con_piu_unita_base(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    latte = await gruppo(fabbrica, io)
    ps = await prodotto(fabbrica, io, latte, nome="Latte PS", marca="Granarolo")
    await formato_originale(fabbrica, io, ps, quantita=Decimal("1"), unita="L")
    intero = await prodotto(
        fabbrica, io, latte, nome="Latte intero", dimensione_base=Decimal("0.5")
    )
    # Un giorno prima, più latte: non è l'ultimo acquisto.
    await acquisto(fabbrica, io, ps, data_ora=datetime(2026, 11, 7, 9), quantita=Decimal("6"))
    # Lo stesso giorno: Lidl alle 10 con più latte, Coop alle 18. Vale la Coop.
    await acquisto(fabbrica, io, intero, data_ora=datetime(2026, 11, 8, 10), quantita=Decimal("8"))
    coop = await scontrino(fabbrica, io, data_ora=datetime(2026, 11, 8, 18), catena="coop")
    # Nello scontrino Coop: 3 pezzi da 0,5 L (1,5 L) e due righe da 1 pezzo da 1 L (2 L).
    # Vince la quantità maggiore in `unità_base`, non in pezzi.
    await riga(fabbrica, io, coop, intero, quantita=Decimal("3"), testo_grezzo="LATTE INT")
    await riga(fabbrica, io, coop, ps, quantita=Decimal("1"), testo_grezzo="LATTE PS")
    await riga(fabbrica, io, coop, ps, quantita=Decimal("1"), testo_grezzo="LATTE PS")
    await _ricalcola(fabbrica, io)

    assert (await _voci(fabbrica, io))[latte].ultimo_acquisto == UltimoAcquisto(
        catena=Catena.COOP,
        nome_prodotto="Latte PS",
        marca="Granarolo",
        dimensione_originale_quantita=Decimal("1"),
        dimensione_originale_unita="L",
        unita_di_vendita=UnitaDiVendita.PEZZO,
        quantita=Decimal("2"),
    )


async def test_la_stima_e_quella_di_inventory_item_col_numero_di_acquisti(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    # Livello 0: un acquisto.
    latte = await gruppo(fabbrica, io, durata_tipica_giorni=7)
    await acquisto(
        fabbrica, io, await prodotto(fabbrica, io, latte), data_ora=datetime(2026, 11, 2, 9)
    )
    # Livello 1: tre acquisti a peso variabile; l'ultimo acquisto è in kg.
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
    for giorno, kg in ((1, "1"), (4, "0.9"), (8, "0.845")):
        await acquisto(
            fabbrica, io, a_peso, data_ora=datetime(2026, 11, giorno, 9), quantita=Decimal(kg)
        )
    await _ricalcola(fabbrica, io)

    voci = await _voci(fabbrica, io)
    assert set(voci) == {latte, banane}
    assert (voci[latte].nome_gruppo, voci[latte].unita_base, voci[latte].tipo_durata) == (
        "latte",
        UnitaBase.L,
        TipoDurata.DURATA_STIMATA,
    )
    assert (voci[latte].stima, voci[latte].numero_acquisti) == (
        Stima(
            livello=0,
            livello_confidenza=LivelloConfidenza.BASSA,
            data_ultimo_acquisto=date(2026, 11, 2),
            quantita_ultimo_acquisto=Decimal("1.000"),
            tasso_consumo=None,
            durata_stimata_giorni=7,
        ),
        1,
    )
    # (1 + 0,9) kg in 7 giorni, alla scala della colonna.
    assert (voci[banane].stima, voci[banane].numero_acquisti) == (
        Stima(
            livello=1,
            livello_confidenza=LivelloConfidenza.MEDIA,
            data_ultimo_acquisto=date(2026, 11, 8),
            quantita_ultimo_acquisto=Decimal("0.845"),
            tasso_consumo=Decimal("0.2714"),
            durata_stimata_giorni=None,
        ),
        3,
    )
    assert voci[banane].ultimo_acquisto == UltimoAcquisto(
        catena=Catena.LIDL,
        nome_prodotto="Banane",
        marca=None,
        dimensione_originale_quantita=None,
        dimensione_originale_unita=None,
        unita_di_vendita=UnitaDiVendita.PESO_VARIABILE,
        quantita=Decimal("0.845"),
    )


async def test_non_rivisto_se_un_prodotto_che_ha_contribuito_e_auto_o_ha_il_formato_stimato(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9)
    # Un prodotto `auto`, con un altro `rivisto`.
    latte = await gruppo(fabbrica, io)
    await acquisto(
        fabbrica, io, await prodotto(fabbrica, io, latte, stato="rivisto"), data_ora=giorno
    )
    await acquisto(
        fabbrica, io, await prodotto(fabbrica, io, latte, nome="Latte PS"), data_ora=giorno
    )
    # `rivisto` col formato stimato.
    yogurt = await gruppo(fabbrica, io, nome="yogurt", categoria="yogurt e dessert")
    stimato = await prodotto(
        fabbrica, io, yogurt, nome="Yogurt", stato="rivisto", dimensione_stimata=True
    )
    await acquisto(fabbrica, io, stimato, data_ora=giorno, testo_grezzo="YOGURT")
    # Tutti `rivisto` col formato confermato; un prodotto `auto` le cui righe non contano
    # (`unità_base` diversa dal gruppo) non ha contribuito.
    acqua = await gruppo(fabbrica, io, nome="acqua", categoria="bevande")
    naturale = await prodotto(fabbrica, io, acqua, nome="Acqua", stato="rivisto")
    await acquisto(fabbrica, io, naturale, data_ora=giorno, testo_grezzo="ACQUA")
    in_kg = await prodotto(fabbrica, io, acqua, nome="Acqua in kg", unita_base="kg")
    await acquisto(fabbrica, io, in_kg, data_ora=giorno, testo_grezzo="ACQUA KG")
    await _ricalcola(fabbrica, io)

    voci = await _voci(fabbrica, io)
    assert {g: v.non_rivisto for g, v in voci.items()} == {
        latte: True,
        yogurt: True,
        acqua: False,
    }


async def test_dopo_la_conferma_del_prodotto_il_segno_cade_senza_ricalcolo(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    latte = await gruppo(fabbrica, io)
    uht = await prodotto(fabbrica, io, latte, dimensione_stimata=True)
    await acquisto(fabbrica, io, uht, data_ora=datetime(2026, 11, 2, 9))
    await _ricalcola(fabbrica, io)
    assert (await _voci(fabbrica, io))[latte].non_rivisto is True

    async with fabbrica() as session, session.begin():
        assert await conferma_prodotto(session, user_id=io, product_id=uht) is True

    assert (await _voci(fabbrica, io))[latte].non_rivisto is False


async def test_la_voce_rimasta_senza_righe_valide_non_si_restituisce(fabbrica: Fabbrica) -> None:
    io = await utente(fabbrica)
    giorno = datetime(2026, 11, 2, 9)
    latte = await gruppo(fabbrica, io)
    riga_del_latte = await acquisto(
        fabbrica, io, await prodotto(fabbrica, io, latte), data_ora=giorno
    )
    pane = await gruppo(fabbrica, io, nome="pane", unita_base="pezzo", categoria="pane fresco")
    pagnotta = await prodotto(fabbrica, io, pane, dimensione_base=None, unita_base=None)
    await acquisto(fabbrica, io, pagnotta, data_ora=giorno, testo_grezzo="PANE")
    await _ricalcola(fabbrica, io)
    # La riga del latte torna da abbinare e il ricalcolo non segue (fallito).
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(ReceiptLine).where(ReceiptLine.id == riga_del_latte).values(product_id=None)
        )

    assert set(await _voci(fabbrica, io)) == {pane}


async def test_l_altro_utente_non_vede_le_voci_ne_gli_ultimi_acquisti(fabbrica: Fabbrica) -> None:
    io, altro = await utente(fabbrica), await utente(fabbrica)
    assert await _voci(fabbrica, io) == {}
    # L'altro compra latte più tardi e in un'altra catena.
    suo_latte = await gruppo(fabbrica, altro)
    suo = await prodotto(fabbrica, altro, suo_latte, nome="Latte suo", stato="auto")
    await acquisto(fabbrica, altro, suo, data_ora=datetime(2026, 11, 9, 9), catena="eurospin")
    await _ricalcola(fabbrica, altro)
    mio_latte = await gruppo(fabbrica, io)
    mio = await prodotto(fabbrica, io, mio_latte, nome="Latte mio", stato="rivisto")
    await acquisto(fabbrica, io, mio, data_ora=datetime(2026, 11, 2, 9), catena="coop")
    await _ricalcola(fabbrica, io)

    mie = await _voci(fabbrica, io)
    assert set(mie) == {mio_latte}
    assert (
        mie[mio_latte].ultimo_acquisto.catena,
        mie[mio_latte].ultimo_acquisto.nome_prodotto,
        mie[mio_latte].numero_acquisti,
        mie[mio_latte].non_rivisto,
    ) == (Catena.COOP, "Latte mio", 1, False)
    assert set(await _voci(fabbrica, altro)) == {suo_latte}


async def test_la_lettura_fa_tre_query_qualunque_sia_il_numero_dei_gruppi(
    fabbrica: Fabbrica,
) -> None:
    io = await utente(fabbrica)
    for nome in ("latte", "yogurt", "acqua"):
        g = await gruppo(fabbrica, io, nome=nome)
        await acquisto(
            fabbrica,
            io,
            await prodotto(fabbrica, io, g, nome=nome),
            data_ora=datetime(2026, 11, 2, 9),
            testo_grezzo=nome.upper(),
        )
    await _ricalcola(fabbrica, io)
    query: list[str] = []

    def conta(_conn, _cursor, statement: str, *_: object) -> None:
        query.append(statement)

    motore = fabbrica.kw["bind"].sync_engine
    event.listen(motore, "before_cursor_execute", conta)
    try:
        voci = await _voci(fabbrica, io)
    finally:
        event.remove(motore, "before_cursor_execute", conta)

    assert len(voci) == 3
    # Righe valide, `inventory_item` col gruppo, feedback (ADR 0029).
    assert len(query) == 3


async def test_col_tasso_salvato_a_4_decimali_scorta_e_lista_non_arrotondano_l_errore(
    fabbrica: Fabbrica,
) -> None:
    # Revisione, difetto 1: il tasso 1/3 o 1/7 si salva 0,3333 o 0,1429 e le pagine ricalcolano
    # da lì. Latte: 1 L ogni 3 giorni dal 1/11 al 10/11 (almeno 7 giorni per il livello 1,
    # difetto 5); uova: 1 pezzo il 1/11 e l'8/11.
    io = await utente(fabbrica)
    latte = await gruppo(fabbrica, io)
    ps = await prodotto(fabbrica, io, latte)
    for giorno in (1, 4, 7, 10):
        await acquisto(fabbrica, io, ps, data_ora=datetime(2026, 11, giorno, 9))
    uova = await gruppo(fabbrica, io, nome="uova", unita_base="pezzo", categoria="uova")
    uovo = await prodotto(fabbrica, io, uova, nome="Uovo", dimensione_base=None, unita_base=None)
    for giorno in (1, 8):
        await acquisto(
            fabbrica, io, uovo, data_ora=datetime(2026, 11, giorno, 9), testo_grezzo="UOVO"
        )
    await _ricalcola(fabbrica, io)

    voci = await _voci(fabbrica, io)
    del_latte, delle_uova = voci[latte], voci[uova]

    assert del_latte.stima.tasso_consumo == Decimal("0.3333")
    assert scorta(del_latte.stima, del_latte.tipo_durata, oggi=date(2026, 11, 13)) == Scorta(
        StatoScorta.PROBABILMENTE_FINITO, Decimal(0), date(2026, 11, 13)
    )
    assert delle_uova.stima.tasso_consumo == Decimal("0.1429")
    in_lista = da_comprare(delle_uova.stima, delle_uova.tipo_durata, oggi=date(2026, 11, 15))
    assert in_lista is not None
    assert arrotonda_quantita(in_lista, UnitaBase.PEZZO) == 2
