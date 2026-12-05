"""Promemoria dell'ultimo acquisto (ticket 07 di magazzino-lista), mostrato nelle righe di
`/lista`: logica pura, senza database né NiceGUI."""

from decimal import Decimal

import pytest
from spesometro_core import Catena, UnitaDiVendita
from spesometro_db.magazzino import UltimoAcquisto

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
