"""Testi e ordinamento di `/offerte` (ticket 10)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from spesometro_db.volantini import OffertaLetta
from spesometro_web.volantini import testi


def test_prezzo_unitario_con_unita_o_trattino() -> None:
    assert testi.testo_prezzo_unitario(Decimal("2.5833"), "kg") == "2,58 €/kg"
    assert testi.testo_prezzo_unitario(Decimal("1.2"), "L") == "1,20 €/l"
    assert testi.testo_prezzo_unitario(Decimal("0.415"), "pezzo") == "0,42 €/pezzo"
    assert testi.testo_prezzo_unitario(None, "kg") == "—"


def test_condizione_con_quantita_minima_e_limite() -> None:
    assert testi.testo_condizione("nessuna", None, None) == "—"
    assert testi.testo_condizione("carta_fedelta", None, None) == "con carta fedeltà"
    assert testi.testo_condizione("multi_acquisto", 2, None) == "multi-acquisto da 2"
    assert testi.testo_condizione("nessuna", None, 4) == "max 4 pezzi"
    assert testi.testo_condizione("carta_fedelta", None, 1) == "con carta fedeltà, max 1 pezzo"


def test_testo_con_marca_e_confidenza() -> None:
    assert testi.testo_con_marca("Latte intero", "Milbona") == "Milbona — Latte intero"
    assert testi.testo_con_marca("Milbona latte", "Milbona") == "Milbona latte"
    assert testi.testo_con_marca("Latte", None) == "Latte"
    assert testi.testo_confidenza(Decimal("0.857")) == "0,86"
    assert testi.testo_confidenza(None) == "—"


def _offerta(catena: str, testo: str, gruppo: str | None) -> OffertaLetta:
    valori: dict[str, Any] = {
        "id": uuid.uuid4(),
        "catena": catena,
        "testo_grezzo": testo,
        "marca": None,
        "prezzo_confezione": Decimal("1"),
        "prezzo_unitario": None,
        "unita": None,
        "condizione": "nessuna",
        "quantita_minima": None,
        "limite_pezzi": None,
        "validita_da": date(2026, 12, 1),
        "validita_a": date(2026, 12, 7),
        "group_id": uuid.uuid4() if gruppo else None,
        "nome_gruppo": gruppo,
        "confidenza": None,
    }
    return OffertaLetta(**valori)


def test_offerte_per_catena_in_ordine_e_solo_mappate_di_default() -> None:
    offerte = [
        _offerta("coop", "Pasta", "pasta"),
        _offerta("lidl", "Yogurt", "yogurt"),
        _offerta("lidl", "Latte B", "latte"),
        _offerta("lidl", "Latte A", "latte"),
        _offerta("lidl", "Detersivo", None),
        _offerta("eurospin", "Sapone", None),
    ]
    mappate = testi.offerte_per_catena(offerte, tutte=False)
    assert [(c, [o.testo_grezzo for o in os]) for c, os in mappate] == [
        ("lidl", ["Latte A", "Latte B", "Yogurt"]),
        ("coop", ["Pasta"]),
    ]
    tutte = testi.offerte_per_catena(offerte, tutte=True)
    assert [(c, [o.testo_grezzo for o in os]) for c, os in tutte] == [
        ("lidl", ["Latte A", "Latte B", "Yogurt", "Detersivo"]),
        ("eurospin", ["Sapone"]),
        ("coop", ["Pasta"]),
    ]
