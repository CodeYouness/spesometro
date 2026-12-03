"""Pagina `/lista`, logica pura (in CI, senza database né NiceGUI): promemoria dell'ultimo
acquisto, nomi e ordine delle sezioni (ticket 07 di magazzino-lista)."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from spesometro_core import Catena, LivelloConfidenza, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.magazzino import Stima
from spesometro_db.magazzino import UltimoAcquisto, VoceMagazzino

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.magazzino import testi


def _ultimo(
    nome: str = "Latte PS",
    *,
    marca: str | None = None,
    formato: tuple[str, str] | None = ("1.000", "L"),
    quantita: str = "2",
    a_peso: bool = False,
) -> UltimoAcquisto:
    return UltimoAcquisto(
        catena=Catena.LIDL,
        nome_prodotto=nome,
        marca=marca,
        dimensione_originale_quantita=None if formato is None else Decimal(formato[0]),
        dimensione_originale_unita=None if formato is None else formato[1],
        unita_di_vendita=UnitaDiVendita.PESO_VARIABILE if a_peso else UnitaDiVendita.PEZZO,
        quantita=Decimal(quantita),
    )


@pytest.mark.parametrize(
    ("ultimo", "atteso"),
    [
        (_ultimo(), "l'ultima volta: Latte PS 1 L × 2"),
        (_ultimo(formato=("0.500", "L"), quantita="2.000"), "l'ultima volta: Latte PS 0,5 L × 2"),
        (_ultimo("Pane", formato=None, quantita="1"), "l'ultima volta: Pane × 1"),
        (
            _ultimo("Latte intero", marca="Granarolo", formato=("1", "L")),
            "l'ultima volta: Latte intero (Granarolo) 1 L × 2",
        ),
        # A peso variabile: il peso, senza «×» (decisione 6 del 3/12).
        (
            _ultimo("Banane", formato=None, quantita="0.812", a_peso=True),
            "l'ultima volta: Banane ≈ 0,8 kg",
        ),
    ],
)
def test_il_promemoria_dice_cosa_si_e_comprato_l_ultima_volta(
    ultimo: UltimoAcquisto, atteso: str
) -> None:
    assert testi.testo_promemoria(ultimo) == atteso


@pytest.mark.parametrize(
    ("formato", "atteso"),
    [
        # Come le salva la regex della normalizzazione (minuscole, `lt` e `gr` già ridotte).
        pytest.param(("1", "l"), "Prodotto 1 L × 2", id="l della regex"),
        pytest.param(("1.5", "l"), "Prodotto 1,5 L × 2", id="1,5 l"),
        pytest.param(("500", "g"), "Prodotto 500 g × 2", id="g"),
        pytest.param(("500", "ml"), "Prodotto 500 ml × 2", id="ml"),
        pytest.param(("33", "cl"), "Prodotto 33 cl × 2", id="cl"),
        pytest.param(("1", "kg"), "Prodotto 1 kg × 2", id="kg"),
        # Come le salva il modello (`unita_base`) o la revisione (`UNITA_FORMATO`).
        pytest.param(("1", "L"), "Prodotto 1 L × 2", id="L del modello"),
        pytest.param(("6", "pezzo"), "Prodotto 6 pezzi × 2", id="6 pezzo"),
        pytest.param(("1", "pezzo"), "Prodotto 1 pezzo × 2", id="1 pezzo"),
        # Forme stampate o scritte a mano.
        pytest.param(("1", "LT"), "Prodotto 1 L × 2", id="LT"),
        pytest.param(("250", "GR"), "Prodotto 250 g × 2", id="GR"),
        pytest.param(("1", "Kg"), "Prodotto 1 kg × 2", id="Kg"),
        pytest.param(("4", "pz"), "Prodotto 4 pezzi × 2", id="pz"),
    ],
)
def test_il_promemoria_scrive_l_unita_in_forma_leggibile(
    formato: tuple[str, str], atteso: str
) -> None:
    ultimo = _ultimo("Prodotto", formato=formato)

    assert testi.testo_promemoria(ultimo) == f"l'ultima volta: {atteso}"


def test_le_sezioni_hanno_il_nome_della_catena_e_altra_e_altro_negozio() -> None:
    assert [testi.nome_sezione(c) for c in testi.ORDINE_CATENE] == [
        "Lidl", "Eurospin", "Coop", "Altro negozio",
    ]  # fmt: skip
    assert set(testi.ORDINE_CATENE) == set(Catena)


OGGI = date(2026, 11, 25)


def _voce(
    nome: str,
    catena: Catena,
    *,
    comprato: date = date(2026, 11, 19),
    tipo_durata: TipoDurata = TipoDurata.DURATA_STIMATA,
) -> VoceMagazzino:
    """Una voce al livello 0 di 1 L, 7 giorni di durata: comprata 6 giorni fa entra in lista."""
    return VoceMagazzino(
        group_id=uuid.uuid5(uuid.NAMESPACE_DNS, nome),
        nome_gruppo=nome,
        unita_base=UnitaBase.L,
        tipo_durata=tipo_durata,
        stima=Stima(
            livello=0,
            livello_confidenza=LivelloConfidenza.BASSA,
            data_ultimo_acquisto=comprato,
            quantita_ultimo_acquisto=Decimal("1"),
            tasso_consumo=None,
            durata_stimata_giorni=None if tipo_durata is TipoDurata.NON_DEPERIBILE else 7,
        ),
        numero_acquisti=1,
        ultimo_acquisto=replace(_ultimo(nome), catena=catena),
        non_rivisto=False,
    )


def test_la_lista_e_divisa_per_catena_nell_ordine_fisso_e_per_nome_dentro_la_sezione() -> None:
    voci = [
        _voce("uova", Catena.ALTRA),
        _voce("yogurt", Catena.LIDL),
        _voce("burro", Catena.LIDL),
        _voce("panna", Catena.COOP),
        # Comprato ieri: nei giorni di attesa non entra.
        _voce("mele", Catena.EUROSPIN, comprato=date(2026, 11, 24)),
        # `non_deperibile` al livello 0: mai in lista.
        _voce("sale", Catena.EUROSPIN, tipo_durata=TipoDurata.NON_DEPERIBILE),
    ]

    sezioni = testi.sezioni_lista(voci, oggi=OGGI)

    assert [
        (catena, [voce.nome_gruppo for voce, _ in voci_della_sezione])
        for catena, voci_della_sezione in sezioni
    ] == [
        (Catena.LIDL, ["burro", "yogurt"]),
        (Catena.COOP, ["panna"]),
        (Catena.ALTRA, ["uova"]),
    ]
    # 1 L per 14 giorni su 7 di durata, non arrotondata: la arrotonda `testo_quantita`.
    assert {
        quantita for _, voci_della_sezione in sezioni for _, quantita in voci_della_sezione
    } == {Decimal(2)}


def test_senza_nulla_da_comprare_non_ci_sono_sezioni() -> None:
    assert testi.sezioni_lista([_voce("mele", Catena.LIDL, comprato=OGGI)], oggi=OGGI) == []
