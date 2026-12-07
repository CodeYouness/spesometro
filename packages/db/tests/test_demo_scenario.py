"""Scenario sintetico dell'account demo, senza database (ticket 01 di `account-demo`)."""

import re
import uuid
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core import Attributo, Catena, TipoEsclusione
from spesometro_core.lista import GIORNI_PER_LA_CATENA_ABITUALE
from spesometro_db.demo.scenario import (
    NAMESPACE_DEMO,
    STORICO_GIORNI,
    id_demo,
    scenario,
    validita_dei_volantini,
)

MERCOLEDI = date(2026, 12, 16)
DOMENICA = date(2026, 12, 20)

# Lista minima di marche reali (e marche proprie delle catene) che non devono comparire.
MARCHE_VIETATE = (
    "barilla", "de cecco", "mulino bianco", "lavazza", "kimbo", "parmalat", "granarolo",
    "galbani", "rio mare", "mutti", "ferrero", "nutella", "san benedetto", "levissima",
    "dash", "scottex", "milbona", "italiamo", "combino", "deluxe", "tre mulini", "amo essere",
    "fior fiore", "vivi verde", "esselunga", "conad", "carrefour",
)  # fmt: skip


def _testi(s) -> list[str]:
    """Tutti i testi liberi dello scenario: nomi, alias, righe, offerte, insegne."""
    testi = [g.nome for g in s.gruppi] + [p.nome for p in s.prodotti]
    testi += [a.testo_grezzo for a in s.alias]
    testi += [r.testo_grezzo for sc in s.scontrini for r in sc.righe]
    testi += [o.testo_grezzo for v in s.volantini for o in v.offerte]
    testi += [v.insegna or "" for v in s.volantini] + [s.preferenze.insegna_coop or ""]
    return testi


def test_stesso_oggi_stesso_scenario() -> None:
    assert scenario(MERCOLEDI) == scenario(MERCOLEDI)


def test_id_stabili_da_chiavi_leggibili() -> None:
    assert id_demo("gruppo/latte") == uuid.uuid5(NAMESPACE_DEMO, "gruppo/latte")
    assert id_demo("gruppo/latte") == uuid.UUID("bf0b3bf6-6cb3-58ad-83df-af007c3a9b7e")
    a, b = scenario(MERCOLEDI), scenario(DOMENICA)
    # Catalogo e scontrini hanno gli stessi id qualunque sia `oggi`: le chiavi sono relative.
    assert [g.id for g in a.gruppi] == [g.id for g in b.gruppi]
    assert [p.id for p in a.prodotti] == [p.id for p in b.prodotti]
    assert [sc.id for sc in a.scontrini] == [sc.id for sc in b.scontrini]


def test_id_tutti_diversi() -> None:
    s = scenario(MERCOLEDI)
    ids = [g.id for g in s.gruppi] + [p.id for p in s.prodotti] + [a.id for a in s.alias]
    ids += [sc.id for sc in s.scontrini] + [r.id for sc in s.scontrini for r in sc.righe]
    ids += [v.id for v in s.volantini] + [o.id for v in s.volantini for o in v.offerte]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("oggi", [MERCOLEDI, DOMENICA, date(2027, 3, 1)])
def test_storico_di_4_mesi_fino_a_ieri(oggi: date) -> None:
    giorni = [sc.data_ora.date() for sc in scenario(oggi).scontrini]
    assert max(giorni) == oggi - timedelta(days=4)
    assert min(giorni) >= oggi - timedelta(days=STORICO_GIORNI)
    assert all(g <= oggi - timedelta(days=1) for g in giorni)
    # Dentro i 4 mesi di calendario prima di oggi (1/3 → 1/11).
    quattro_mesi_fa = date(oggi.year - (oggi.month <= 4), (oggi.month - 5) % 12 + 1, oggi.day)
    assert min(giorni) >= quattro_mesi_fa


def test_lidl_ha_piu_giorni_di_spesa_negli_ultimi_90_giorni() -> None:
    s = scenario(MERCOLEDI)
    inizio = MERCOLEDI - timedelta(days=GIORNI_PER_LA_CATENA_ABITUALE)
    giorni = {(sc.data_ora.date(), sc.catena) for sc in s.scontrini if sc.data_ora.date() > inizio}
    per_catena = Counter(c for _, c in giorni)
    assert per_catena[Catena.LIDL] > per_catena[Catena.EUROSPIN] > 0
    assert per_catena[Catena.LIDL] > per_catena[Catena.COOP] > 0
    # Lidl ogni settimana, Eurospin e Coop una volta al mese.
    assert per_catena[Catena.LIDL] >= 12
    assert per_catena[Catena.EUROSPIN] <= 4 and per_catena[Catena.COOP] <= 4


def test_totali_coerenti_e_righe_valide() -> None:
    s = scenario(MERCOLEDI)
    prodotti = {p.id for p in s.prodotti}
    alias = {(a.catena, a.testo_grezzo) for a in s.alias}
    for sc in s.scontrini:
        assert sc.righe
        assert sc.totale == sum((r.prezzo - r.sconto for r in sc.righe), Decimal(0))
        for r in sc.righe:
            assert r.product_id in prodotti
            assert r.quantita > 0 and r.prezzo > 0 and 0 <= r.sconto < r.prezzo
            assert (sc.catena, r.testo_grezzo) in alias
    assert any(r.sconto > 0 for sc in s.scontrini for r in sc.righe)
    # Al più uno scontrino per catena e giorno, chiave naturale distinta.
    assert len({(sc.catena, sc.data_ora, sc.totale) for sc in s.scontrini}) == len(s.scontrini)


def test_catalogo_coerente() -> None:
    s = scenario(MERCOLEDI)
    assert 30 <= len(s.gruppi) <= 40
    gruppi = {g.id: g for g in s.gruppi}
    for p in s.prodotti:
        assert p.unita_base is gruppi[p.group_id].unita_base
    assert len({g.unita_base for g in s.gruppi}) == 3
    assert len({g.tipo_durata for g in s.gruppi}) == 3
    assert len({(a.catena, a.testo_grezzo) for a in s.alias}) == len(s.alias)
    # Il prodotto «da verificare»: attributi non confermati, senza frutta a guscio.
    non_verificati = [p for p in s.prodotti if not p.attributi_verificati]
    assert len(non_verificati) == 1
    assert Attributo.FRUTTA_A_GUSCIO not in non_verificati[0].attributi
    assert any(p.dimensione_stimata for p in s.prodotti)


def test_nessuna_marca_reale() -> None:
    testo = "\n".join(_testi(scenario(MERCOLEDI))).casefold()
    trovate = [m for m in MARCHE_VIETATE if re.search(rf"\b{re.escape(m)}\b", testo)]
    assert trovate == []


@pytest.mark.parametrize(
    ("oggi", "da", "a"),
    [
        (MERCOLEDI, date(2026, 12, 14), date(2026, 12, 20)),
        (date(2026, 12, 14), date(2026, 12, 14), date(2026, 12, 20)),
        (date(2026, 12, 19), date(2026, 12, 14), date(2026, 12, 27)),
        (DOMENICA, date(2026, 12, 14), date(2026, 12, 27)),
    ],
)
def test_volantini_della_settimana(oggi: date, da: date, a: date) -> None:
    assert validita_dei_volantini(oggi) == (da, a)
    s = scenario(oggi)
    assert {v.catena for v in s.volantini} == {Catena.LIDL, Catena.EUROSPIN, Catena.COOP}
    for v in s.volantini:
        assert (v.validita_da, v.validita_a) == (da, a)
        assert 10 <= len(v.offerte) <= 13
    assert len({v.sha256 for v in s.volantini}) == 3
    coop = next(v for v in s.volantini if v.catena is Catena.COOP)
    assert coop.insegna == s.preferenze.insegna_coop


def test_preferenze_ed_esclusioni() -> None:
    s = scenario(MERCOLEDI)
    assert s.preferenze.catena_abituale is None
    assert s.preferenze.carte_fedelta == (Catena.LIDL,)
    assert s.preferenze.insegna_coop
    assert s.preferenze.risparmio_minimo_per_negozio == 5 and s.preferenze.max_negozi == 2
    assert [(e.attributo, e.tipo) for e in s.esclusioni] == [
        (Attributo.FRUTTA_A_GUSCIO, TipoEsclusione.ALLERGIA)
    ]
