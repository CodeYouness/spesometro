"""Testi e ordini di `/prezzi` (ADR 0043): funzioni pure."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core import Catena, LivelloConfidenza
from spesometro_core.indice_prezzi import (
    AndamentoPrezzi,
    Indice,
    Paniere,
    ProdottoComprato,
    RigaComprata,
    StoricoCorto,
    andamento_prezzi,
)
from spesometro_web.prezzi import testi

D = Decimal
OGGI = date(2026, 12, 28)
ADESSO = OGGI - timedelta(days=3)


def _andamento(
    prezzi: dict[str, tuple[str, str]], *, giorni_fa: int = 200, a_peso: bool = False
) -> AndamentoPrezzi:
    """Un gruppo per nome, col prezzo di allora e quello di adesso."""
    righe = [
        RigaComprata(
            giorno=giorno,
            catena=Catena.LIDL,
            quantita=D("0.5") if a_peso else D(1),
            prezzo=D(prezzo),
            sconto=D(0),
            prodotto=ProdottoComprato(
                product_id=uuid.uuid5(uuid.NAMESPACE_OID, nome),
                nome=f"{nome} 1 L",
                a_peso=a_peso,
                non_rivisto=False,
                group_id=uuid.uuid5(uuid.NAMESPACE_OID, f"g/{nome}"),
                nome_gruppo=nome,
                categoria=None,
            ),
        )
        for nome, coppia in prezzi.items()
        for giorno, prezzo in zip((OGGI - timedelta(days=giorni_fa), ADESSO), coppia, strict=True)
    ]
    risultato = andamento_prezzi(righe, oggi=OGGI)
    assert isinstance(risultato, AndamentoPrezzi)
    return risultato


CINQUE = {n: ("1.00", "1.04") for n in ("a", "b", "c", "d", "e")}


@pytest.mark.parametrize(
    ("variazione", "confidenza", "atteso"),
    [
        ("0.0423", LivelloConfidenza.ALTA, "+4,2%"),
        ("-0.0305", LivelloConfidenza.MEDIA, "−3,1%"),
        ("0.0004", LivelloConfidenza.ALTA, "0%"),
        ("-0.0004", LivelloConfidenza.ALTA, "0%"),
        ("0.0423", LivelloConfidenza.BASSA, "circa +4%"),
    ],
)
def test_variazione(variazione: str, confidenza: LivelloConfidenza, atteso: str) -> None:
    assert testi.testo_variazione(Indice(Paniere(D(1), 1 + D(variazione)), confidenza)) == atteso


def test_il_titolo_porta_la_distanza_tra_i_periodi() -> None:
    # 200 giorni fa contro 55 giorni fa: 145 giorni, 5 mesi.
    assert testi.titolo_prezzi(_andamento(CINQUE)) == "I tuoi prezzi: circa +4% in 5 mesi"
    a_un_anno = _andamento(CINQUE, giorni_fa=367)
    assert testi.titolo_prezzi(a_un_anno) == "I tuoi prezzi: circa +4% in un anno"


def test_il_paniere_in_euro() -> None:
    testo = testi.testo_paniere(_andamento(CINQUE))

    assert testo is not None and "5,00 €" in testo and "5,20 €" in testo


def test_sotto_soglia_dice_cosa_manca_e_nessuna_percentuale() -> None:
    andamento = _andamento({"a": ("1.00", "1.10")})

    assert testi.titolo_prezzi(andamento) == "I tuoi prezzi"
    assert testi.testo_paniere(andamento) is None
    assert "almeno 5 voci" in testi.testo_sotto_soglia(andamento)
    assert "1 voce, il 100%" in testi.testo_sotto_soglia(andamento)


def test_storico_corto_dice_la_data() -> None:
    testo = testi.testo_storico_corto(StoricoCorto(date(2026, 11, 20), date(2027, 3, 11)))

    assert "20/11/2026" in testo and "11/03/2027" in testo


def test_i_prezzi_di_un_confronto() -> None:
    [a_pezzo] = _andamento({"latte": ("1.09", "1.15")}).gruppi
    [a_peso] = _andamento({"mele": ("1.00", "1.05")}, a_peso=True).gruppi

    assert testi.testo_confronto(a_pezzo.confronti[0]) == "Lidl · 1,09 → 1,15 €/pezzo"
    assert testi.testo_prezzi(a_peso.confronti[0]) == "2,00 → 2,10 €/kg"
    assert testi.testo_differenza(a_pezzo) == "+0,06 €"


def test_sezioni_e_ordine() -> None:
    prezzi = {
        "su poco": ("1.00", "1.10"),
        "su tanto": ("1.00", "1.50"),
        "quasi fermo": ("10.00", "10.04"),  # +0,4%: si legge 0%
        "giù poco": ("1.00", "0.90"),
        "giù tanto": ("2.00", "1.20"),
    }

    sezioni = testi.sezioni(_andamento(prezzi).gruppi)

    assert [(nome, [g.nome for g in gruppi]) for nome, gruppi in sezioni] == [
        ("Aumentati", ["su tanto", "su poco"]),
        ("Calati", ["giù tanto", "giù poco"]),
        ("Uguali", ["quasi fermo"]),
    ]


SU, PARI, GIU = ("1.00", "1.10"), ("1.00", "1.00"), ("1.00", "0.90")


def test_il_grafico_conta_le_voci_come_il_registro() -> None:
    andamento = _andamento({"a": SU, "b": SU, "c": PARI, "d": GIU})
    parti = testi.parti_del_grafico(andamento)

    assert [(p.voci, p.testo) for p in parti] == [
        (2, "2 aumentate"),
        (1, "1 uguale"),
        (1, "1 calata"),
    ]
    registro = {nome: len(gruppi) for nome, gruppi in testi.sezioni(andamento.gruppi)}
    assert registro == {"Aumentati": 2, "Uguali": 1, "Calati": 1}
    assert testi.descrizione_del_grafico(parti) == (
        "Su 4 voci confrontate: 2 aumentate, 1 uguale, 1 calata"
    )


def test_il_grafico_senza_le_parti_a_zero() -> None:
    parti = testi.parti_del_grafico(_andamento({"a": PARI, "b": PARI, "c": PARI}))

    assert [p.testo for p in parti] == ["3 uguali"]


def test_con_due_voci_niente_grafico() -> None:
    assert testi.parti_del_grafico(_andamento({"a": SU, "b": GIU})) == []


@pytest.mark.parametrize(
    ("molte", "una", "atteso"),
    [
        (("1.00", "1.10"), ("20.00", "15.00"), "ma le calate pesano di più"),
        (("1.00", "0.90"), ("20.00", "25.00"), "ma le aumentate pesano di più"),
        (("1.00", "1.10"), ("20.00", "25.00"), None),
    ],
)
def test_il_grafico_spiega_se_va_al_contrario_della_percentuale(
    molte: tuple[str, str], una: tuple[str, str], atteso: str | None
) -> None:
    testo = testi.testo_del_grafico(_andamento({**dict.fromkeys("abcd", molte), "e": una}))

    assert "5 voci confrontate" in testo
    assert (atteso in testo) if atteso else ("pesano di più" not in testo)
