"""Pagina `/lista`, testi puri (ticket 06 di lista-ottimizzata), senza database né NiceGUI."""

from datetime import UTC, datetime

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.lista import testi


def _riga(**altri: object) -> dict[str, object]:
    return {
        "group_id": "g1",
        "nome": "latte",
        "unita_base": "L",
        "quantita": "2",
        "catena": "coop",
        "prezzo": "0.89",
        "misura": "L",
        "fonte": "offerta",
        "costo": "1.78",
        "scorta_extra": "0",
        "scarti": [],
        **altri,
    }


def test_prezzo_con_misura_e_fonte() -> None:
    assert testi.testo_prezzo(_riga()) == "0,89 €/L, in offerta"
    assert (
        testi.testo_prezzo(_riga(misura="confezione", fonte="riferimento", prezzo="2.5"))
        == "2,50 € a confezione, quanto lo paghi di solito"
    )
    assert testi.testo_prezzo(_riga(prezzo=None, misura=None, fonte=None)) == "prezzo sconosciuto"


def test_costo_assente_senza_prezzo() -> None:
    assert testi.testo_costo(_riga()) == "1,78 €"
    assert testi.testo_costo(_riga(costo=None)) is None


def test_righe_per_catena_nell_ordine_della_proposta_e_totali() -> None:
    proposta = {
        "catene": ["coop", "lidl", "eurospin"],
        "righe": [
            _riga(group_id="a", catena="lidl", costo="1.00"),
            _riga(group_id="b", catena="coop", costo="2.00"),
            _riga(group_id="c", catena="lidl", costo=None),
        ],
    }

    sezioni = testi.righe_per_catena(proposta)

    assert [(c, [r["group_id"] for r in righe]) for c, righe in sezioni] == [
        ("coop", ["b"]),
        ("lidl", ["a", "c"]),
    ]
    assert testi.totale_catena(sezioni[1][1]) == "1,00 €"


def test_totale_col_risparmio_solo_se_positivo() -> None:
    assert testi.testo_totale({"totale": "12.5", "risparmio": "0"}) == "Totale stimato: 12,50 €"
    assert (
        testi.testo_totale({"totale": "12.5", "risparmio": "3.2"})
        == "Totale stimato: 12,50 €, risparmi 3,20 €"
    )


def test_nomi_e_numeri() -> None:
    assert testi.nome_catena("altra") == "Altro negozio"
    assert testi.numero(testi.Decimal("2.000")) == "2"
    assert testi.numero(testi.Decimal("1.50")) == "1,5"


def test_approvata_da_te_in_ora_italiana() -> None:
    quando = datetime(2026, 12, 5, 17, 30, tzinfo=UTC)
    assert testi.testo_approvata_da_te(quando) == "Approvata da te, 05/12/2026 alle 18:30"


def test_catena_abituale_e_viaggio_in_piu() -> None:
    proposta = {"abituale": "lidl", "catene": ["lidl", "coop"]}
    assert testi.testo_ruolo_catena(proposta, "lidl") == "abituale"
    assert testi.testo_ruolo_catena(proposta, "coop") == "+1 viaggio"


def test_la_riga_di_sola_scorta_ha_una_chiave_propria() -> None:
    import uuid
    from decimal import Decimal

    from spesometro_core import Catena, UnitaBase
    from spesometro_core.lista import Riga
    from spesometro_web.lista.serializza import riga_a_json

    gid = uuid.uuid4()
    principale = Riga(gid, "pasta", UnitaBase.KG, Decimal("2"), Catena.LIDL, None, None)
    scorta = Riga(
        gid, "pasta", UnitaBase.KG, Decimal("3"), Catena.EUROSPIN, None, None,
        scorta_extra=Decimal("3"),
    )  # fmt: skip
    insieme = Riga(
        gid, "pasta", UnitaBase.KG, Decimal("5"), Catena.LIDL, None, None,
        scorta_extra=Decimal("3"),
    )  # fmt: skip

    assert riga_a_json(principale)["chiave"] == str(gid)
    assert riga_a_json(scorta)["chiave"] == f"{gid}:scorta"
    assert riga_a_json(scorta)["sola_scorta"] is True
    assert riga_a_json(insieme)["chiave"] == str(gid)


def test_le_catene_della_lista_approvata_vengono_dall_ordine_delle_righe() -> None:
    righe = [
        {"catena": "lidl", "group_id": "a"},
        {"catena": "coop", "group_id": "b"},
        {"catena": "lidl", "group_id": "c"},
    ]

    sezioni = testi.righe_per_catena({"righe": righe})

    assert [(c, [r["group_id"] for r in rr]) for c, rr in sezioni] == [
        ("lidl", ["a", "c"]),
        ("coop", ["b"]),
    ]


def test_quantita_valida() -> None:
    from decimal import Decimal

    assert testi.quantita_valida("1,5") == Decimal("1.5")
    assert testi.quantita_valida("0") == Decimal("0")
    for sbagliata in ("", "due", "-1", "NaN", "inf"):
        assert testi.quantita_valida(sbagliata) is None
    assert testi.testo_quantita_non_valida("due", "latte") == (
        "Quantità non valida per latte: «due». Scrivi un numero, per esempio 2 o 1,5."
    )


def test_quantita_in_pezzi_al_plurale() -> None:
    # Rifiniture 12: «3 pezzi», «1 pezzo», come nel testo da copiare.
    assert testi.testo_quantita_riga({"quantita": "3", "unita_base": "pezzo"}) == "3 pezzi"
    assert testi.testo_quantita_riga({"quantita": "1", "unita_base": "pezzo"}) == "1 pezzo"
    assert testi.testo_quantita_riga({"quantita": "1.5", "unita_base": "L"}) == "1,5 L"
    assert testi.testo_quantita_riga({"quantita": "2.0", "unita_base": "kg"}) == "2 kg"


def test_unita_accanto_al_campo_segue_la_quantita() -> None:
    assert testi.testo_unita_riga({"quantita": "3", "unita_base": "pezzo"}) == "pezzi"
    assert testi.testo_unita_riga({"quantita": "1", "unita_base": "pezzo"}) == "pezzo"
    assert testi.testo_unita_riga({"quantita": "1", "unita_base": "L"}) == "L"
