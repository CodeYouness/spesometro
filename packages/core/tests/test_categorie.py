"""Categorie dei gruppi: lista chiusa del dominio con `tipo_durata` e durata tipica di default
(spec del matching, Q8). I valori attesi sono copiati dalla tabella della spec."""

from spesometro_core.categorie import CATEGORIE, Categoria
from spesometro_core.enumerazioni import TipoDurata

D, S, N = TipoDurata.DURATA_STIMATA, TipoDurata.SCADENZA_REALE, TipoDurata.NON_DEPERIBILE

TABELLA_DELLA_SPEC = {
    "latte e panna": (D, 7),
    "yogurt e dessert": (D, 10),
    "formaggi": (D, 14),
    "uova": (D, 14),
    "burro e margarina": (D, 30),
    "pane fresco": (D, 3),
    "prodotti da forno confezionati": (D, 21),
    "frutta": (D, 7),
    "verdura": (D, 7),
    "carne fresca": (S, None),
    "pesce fresco": (S, None),
    "salumi": (D, 10),
    "pasta, riso e cereali": (N, None),
    "conserve e sughi": (N, None),
    "olio, aceto e condimenti": (N, None),
    "colazione, dolci e snack": (D, 30),
    "surgelati": (N, None),
    "acqua e bibite": (N, None),
    "vino, birra e alcolici": (N, None),
    "caffè e tè": (D, 30),
    "igiene personale": (N, None),
    "pulizia della casa": (N, None),
    "carta e monouso": (N, None),
    "animali": (D, 30),
    "altro": (D, 30),
}


def test_le_categorie_sono_i_25_valori_della_spec_con_tipo_durata_e_durata() -> None:
    assert len(Categoria) == 25
    assert {
        categoria.value: (dati.tipo_durata, dati.durata_tipica_giorni)
        for categoria, dati in CATEGORIE.items()
    } == TABELLA_DELLA_SPEC


def test_ogni_categoria_ha_una_voce_e_la_durata_solo_se_e_stimata() -> None:
    assert set(CATEGORIE) == set(Categoria)
    for dati in CATEGORIE.values():
        if dati.tipo_durata is TipoDurata.DURATA_STIMATA:
            assert dati.durata_tipica_giorni is not None and dati.durata_tipica_giorni > 0
        else:
            assert dati.durata_tipica_giorni is None
