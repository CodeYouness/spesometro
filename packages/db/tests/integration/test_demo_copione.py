"""Accettazione del copione della demo (ticket 03 di `account-demo`, user story 3–6).

Dopo il seed, con le letture e le funzioni vere (`offerte_con_verdetto`, `voci_magazzino`,
`leggi_dati_per_la_lista` e la composizione di `spesometro_core.lista` che usa il grafo della
lista) compaiono tutti i casi del percorso demo, con `oggi` di un mercoledì e di una domenica.
Se il magazzino completo o la lista cambiano le regole, è questo test a dirlo: il copione si
ritocca in `spesometro_db.demo.scenario`.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest
from spesometro_core import Catena, CondizioneOfferta, UnitaBase
from spesometro_core.lista import (
    MotivoScarto,
    Proposta,
    Riga,
    aggiungi_scorta_extra,
    catena_abituale,
    ottimizza,
)
from spesometro_core.magazzino import da_comprare, stima_provvisoria
from spesometro_core.verdetto import Etichetta, offerte_per_la_home
from spesometro_db import create_engine, create_session_factory
from spesometro_db.demo.seed import ripristina_demo
from spesometro_db.lista import leggi_dati_per_la_lista
from spesometro_db.magazzino import VoceMagazzino, ricalcola_magazzino, voci_magazzino
from spesometro_db.revisione import elementi_in_revisione
from spesometro_db.verdetti import OffertaConVerdetto, offerte_con_verdetto
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

Fabbrica = async_sessionmaker[AsyncSession]
DEMO = uuid.UUID("0de70de7-0000-4000-8000-000000000002")
MERCOLEDI = date(2026, 12, 16)
VENERDI = date(2026, 12, 18)  # il giorno dell'ultimo seed in produzione
SABATO = date(2026, 12, 19)  # la presentazione: il seed della sera prima letto il giorno dopo
DOMENICA = date(2026, 12, 20)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@dataclass(frozen=True, slots=True)
class Demo:
    verdetti: list[OffertaConVerdetto]
    voci: list[VoceMagazzino]
    proposta: Proposta
    abituale_dedotta: bool


async def _demo(fabbrica: Fabbrica, oggi: date, *, seed: date | None = None) -> Demo:
    """Seed (il giorno `seed`, di default `oggi`), poi le stesse letture e la stessa
    composizione dei nodi del grafo della lista (`confronta_offerte`, `ottimizza_carrello`),
    senza LangGraph. Con un seed di un altro giorno il magazzino si ricalcola a `oggi`, come
    all'apertura delle pagine e nel ricalcolo notturno."""
    await ripristina_demo(fabbrica, user_id=DEMO, oggi=seed or oggi)
    if seed is not None and seed != oggi:
        async with fabbrica() as session, session.begin():
            await ricalcola_magazzino(session, user_id=DEMO, oggi=oggi)
    verdetti = await offerte_con_verdetto(fabbrica, user_id=DEMO, oggi=oggi)
    async with fabbrica() as session:
        voci = await voci_magazzino(session, user_id=DEMO)
    dati = await leggi_dati_per_la_lista(fabbrica, user_id=DEMO, voci=voci, oggi=oggi)
    p = dati.preferenze
    abituale = catena_abituale(p.catena_abituale, dati.giorni_di_spesa, oggi=oggi)
    assert abituale is not None
    regole = {"carte_fedelta": p.carte_fedelta, "esclusioni": p.esclusioni}
    proposta = ottimizza(
        dati.gruppi,
        abituale=abituale,
        risparmio_minimo=p.risparmio_minimo_per_negozio,
        max_negozi=p.max_negozi,
        **regole,
    )
    proposta = aggiungi_scorta_extra(
        proposta,
        dati.gruppi,
        sconto_minimo=p.scorta_sconto_minimo,
        budget=p.scorta_budget,
        risparmio_minimo=p.risparmio_minimo_per_negozio,
        **regole,
    )
    return Demo(verdetti, voci, proposta, abituale.dedotta)


def _etichette(verdetti: list[OffertaConVerdetto]) -> dict[Etichetta, list[str]]:
    per_etichetta: dict[Etichetta, list[str]] = {}
    for v in verdetti:
        if v.verdetto is not None:
            per_etichetta.setdefault(v.verdetto.etichetta, []).append(v.offerta.testo_grezzo)
    return per_etichetta


@pytest.mark.parametrize(
    "oggi", [MERCOLEDI, VENERDI, DOMENICA], ids=["mercoledi", "venerdi", "domenica"]
)
async def test_copione_delle_offerte(fabbrica: Fabbrica, oggi: date) -> None:
    demo = await _demo(fabbrica, oggi)
    etichette = _etichette(demo.verdetti)
    for attesa in (
        Etichetta.CONVIENE,
        Etichetta.NELLA_NORMA,
        Etichetta.NON_CONVIENE,
        Etichetta.STORICO_INSUFFICIENTE,
        Etichetta.ANOMALO,
        Etichetta.SERVE_CARTA,
        Etichetta.SOLO_SCONTO,  # multi-acquisto su un gruppo al pezzo
    ):
        assert attesa in etichette, f"manca «{attesa}»: {etichette}"
    assert any(v.piu_bassa_tra_le_catene for v in demo.verdetti)
    # Multi-acquisto su un gruppo in kg o L: ha un verdetto vero.
    assert any(
        v.offerta.condizione == CondizioneOfferta.MULTI_ACQUISTO.value
        and v.offerta.unita_base_gruppo != UnitaBase.PEZZO.value
        and v.verdetto is not None
        and v.verdetto.scarto is not None
        for v in demo.verdetti
    )
    # La carta che serve è quella Coop, che la demo non ha.
    assert all(
        v.offerta.catena == Catena.COOP.value
        for v in demo.verdetti
        if v.verdetto is not None and v.verdetto.etichetta is Etichetta.SERVE_CARTA
    )
    # Un'offerta senza gruppo resta in `/offerte`.
    assert any(v.verdetto is None and v.offerta.group_id is None for v in demo.verdetti)
    # In home: prima le «conviene», poi le «storico insufficiente».
    home = offerte_per_la_home(
        demo.verdetti,
        verdetto_di=lambda v: v.verdetto,
        sconto_di=lambda v: v.offerta.sconto_dichiarato,
    )
    assert {v.verdetto.etichetta for v in home if v.verdetto is not None} == {
        Etichetta.CONVIENE,
        Etichetta.STORICO_INSUFFICIENTE,
    }


@pytest.mark.parametrize(
    "oggi", [MERCOLEDI, VENERDI, DOMENICA], ids=["mercoledi", "venerdi", "domenica"]
)
async def test_copione_del_magazzino(fabbrica: Fabbrica, oggi: date) -> None:
    demo = await _demo(fabbrica, oggi)
    livelli = {v.stima.livello for v in demo.voci}
    assert {0, 1, 2} <= livelli
    assert any(stima_provvisoria(v.stima.livello, v.numero_acquisti) for v in demo.voci)
    assert any(not stima_provvisoria(v.stima.livello, v.numero_acquisti) for v in demo.voci)
    da_prendere = [
        v.nome_gruppo
        for v in demo.voci
        if da_comprare(v.stima, v.tipo_durata, oggi=oggi) is not None
    ]
    assert 12 <= len(da_prendere) <= 18, da_prendere


@pytest.mark.parametrize(
    "oggi", [MERCOLEDI, VENERDI, DOMENICA], ids=["mercoledi", "venerdi", "domenica"]
)
async def test_copione_della_lista(fabbrica: Fabbrica, oggi: date) -> None:
    demo = await _demo(fabbrica, oggi)
    p = demo.proposta
    assert p.abituale.catena is Catena.LIDL and demo.abituale_dedotta
    # Seconda catena sopra la soglia di viaggio, terza scartata sotto soglia.
    assert p.catene == (Catena.LIDL, Catena.EUROSPIN), p.spiegazione
    assert p.risparmi[Catena.EUROSPIN] >= Decimal(5), p.spiegazione
    assert p.scartata is not None, p.spiegazione
    catena, risparmio = p.scartata
    assert catena is Catena.COOP and Decimal(0) < risparmio < Decimal(5), p.spiegazione
    assert any("Coop farebbe risparmiare solo" in frase for frase in p.spiegazione)
    righe = p.righe
    assert any(r.catena is Catena.EUROSPIN for r in righe)
    assert any(r.scorta_extra > 0 for r in righe), "nessuna riga di scorta extra"
    assert any(r.prezzo is None for r in righe), "nessuna riga «prezzo sconosciuto»"
    assert any(MotivoScarto.DA_VERIFICARE in r.scarti for r in righe), "nessun «da verificare»"
    assert any(MotivoScarto.SERVE_CARTA in r.scarti for r in righe)
    # Un gruppo, una riga: la scorta extra non apre una seconda riga in un'altra catena.
    gruppi = [r.group_id for r in righe]
    assert len(gruppi) == len(set(gruppi)), [(r.nome, r.catena) for r in righe]
    # Quantità plausibili per una coppia (il pane fresco non si compra a 5 filoni).
    pane = next(r for r in righe if r.nome == "Pane fresco")
    assert pane.quantita <= 3, pane


def _riga(p: Proposta, nome: str) -> Riga:
    return next(r for r in p.righe if r.nome == nome)


@pytest.mark.parametrize(
    ("seed", "oggi"),
    [(MERCOLEDI, MERCOLEDI), (VENERDI, VENERDI), (DOMENICA, DOMENICA), (VENERDI, SABATO)],
    ids=["mercoledi", "venerdi", "domenica", "seed-venerdi-letto-sabato"],
)
async def test_quantita_credibili_in_lista(fabbrica: Fabbrica, seed: date, oggi: date) -> None:
    """Rifiniture 10: l'acqua sono le due confezioni da 9 L dell'offerta Eurospin, il latte non
    supera i 4 L; anche col seed del 18/12 letto il 19/12."""
    demo = await _demo(fabbrica, oggi, seed=seed)
    p = demo.proposta
    acqua = _riga(p, "Acqua naturale")
    assert (acqua.quantita, acqua.catena, acqua.scorta_extra) == (
        Decimal(18),
        Catena.EUROSPIN,
        Decimal(0),
    ), acqua
    latte = _riga(p, "Latte parzialmente scremato UHT")
    assert latte.quantita <= 4, latte
    assert p.catene == (Catena.LIDL, Catena.EUROSPIN), p.spiegazione
    assert p.risparmi[Catena.EUROSPIN] >= Decimal(5), p.spiegazione
    assert p.scartata is not None and p.scartata[0] is Catena.COOP, p.spiegazione


async def test_seed_del_venerdi_letto_il_sabato_tiene_il_copione(fabbrica: Fabbrica) -> None:
    demo = await _demo(fabbrica, SABATO, seed=VENERDI)
    etichette = _etichette(demo.verdetti)
    assert Etichetta.CONVIENE in etichette and Etichetta.STORICO_INSUFFICIENTE in etichette
    assert {0, 1, 2} <= {v.stima.livello for v in demo.voci}
    assert any(r.scorta_extra > 0 for r in demo.proposta.righe)


async def test_la_coda_di_revisione_ha_quattro_abbinamenti_a_confidenza_media(
    fabbrica: Fabbrica,
) -> None:
    await ripristina_demo(fabbrica, user_id=DEMO, oggi=VENERDI)
    async with fabbrica() as session:
        elementi = await elementi_in_revisione(session, user_id=DEMO)
    assert len(elementi) == 4
    assert all(
        e.confidenza is not None and Decimal("0.40") < e.confidenza < Decimal("0.85")
        for e in elementi
    ), elementi
    assert {e.catena for e in elementi} == {Catena.EUROSPIN.value, Catena.COOP.value}
