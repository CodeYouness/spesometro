"""Testi e ordinamento di `/offerte` (ticket 10)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from spesometro_core.verdetto import Etichetta, Misura, Modo, PrezzoConfrontabile, Verdetto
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


def _verdetto(
    etichetta: Etichetta,
    scarto: str | None,
    modo: Modo = Modo.UNITARIO,
    riferimento: str | None = "1.29",
    misura: Misura = Misura.L,
) -> Verdetto:
    return Verdetto(
        etichetta=etichetta,
        scarto=None if scarto is None else Decimal(scarto),
        prezzo_confrontato=PrezzoConfrontabile(Decimal("1"), modo, misura),
        prezzo_di_riferimento=None if riferimento is None else Decimal(riferimento),
        abbinamento_da_confermare=False,
    )


def test_percentuale_con_segno_e_arrotondata() -> None:
    assert testi.percentuale(Decimal("-0.2326")) == "−23%"
    assert testi.percentuale(Decimal("0.075")) == "+8%"
    assert testi.percentuale(Decimal("0.001")) == "0%"


def test_confezione_in_grammi_millilitri_litri_e_pezzi() -> None:
    assert testi.testo_confezione(Decimal("0.5"), "kg") == "500 g"
    assert testi.testo_confezione(Decimal("0.75"), "L") == "750 ml"
    assert testi.testo_confezione(Decimal("1.5"), "L") == "1,5 l"
    assert testi.testo_confezione(Decimal("6"), "pezzo") == "6 pezzi"
    assert testi.testo_confezione(Decimal("1"), "pezzo") == "1 pezzo"
    assert testi.testo_confezione(Decimal("0.0755"), "kg") == "75,5 g"
    assert testi.testo_confezione(None, "kg") is None


def test_testo_del_verdetto_unitario_a_confezione_e_senza_scarto() -> None:
    assert (
        testi.testo_verdetto(_verdetto(Etichetta.CONVIENE, "-0.18"))
        == "Conviene: −18% rispetto a quanto lo paghi di solito"
        " (tu paghi di solito 1,29 € al litro)"
    )
    a_confezione = _verdetto(
        Etichetta.NON_CONVIENE, "0.10", Modo.A_CONFEZIONE, misura=Misura.CONFEZIONE
    )
    assert testi.testo_verdetto(a_confezione) == (
        "Non conviene: +10% rispetto a quanto lo paghi di solito"
        " (tu paghi di solito 1,29 € a confezione, confronto a confezione)"
    )
    assert testi.testo_verdetto(_verdetto(Etichetta.ANOMALO, "-0.85")) == (
        "Prezzo anomalo, controlla l'abbinamento"
    )
    senza_storico = _verdetto(Etichetta.STORICO_INSUFFICIENTE, None, riferimento=None)
    assert testi.testo_verdetto(senza_storico) == "Storico insufficiente"


def test_sconto_dichiarato() -> None:
    assert testi.testo_sconto_dichiarato(Decimal("35.00")) == "sconto dichiarato −35%"
    assert testi.testo_sconto_dichiarato(Decimal("12.5")) == "sconto dichiarato −12,5%"
    assert testi.testo_sconto_dichiarato(None) is None


def test_il_titolo_del_volantino_non_ripete_la_catena() -> None:
    from spesometro_web.volantini import testi as t

    assert t.titolo_volantino("coop", "Coop") == "Coop"
    assert t.titolo_volantino("coop", " COOP ") == "Coop"
    assert t.titolo_volantino("coop", "Coop Alleanza 3.0") == "Coop — Coop Alleanza 3.0"
    assert t.titolo_volantino("lidl", None) == "Lidl"
