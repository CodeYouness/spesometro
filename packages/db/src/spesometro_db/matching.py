"""Matching delle righe di un `Receipt`: normalizza → decide → scrive (spec del matching).

Sta nel pacchetto del database perché l'eval lo rigioca senza NiceGUI.
"""

from dataclasses import replace

from spesometro_core import UnitaBase, UnitaDiVendita
from spesometro_core.matching_modello import (
    GruppoNuovo,
    MotivoRigaNonValida,
    ProdottoNuovo,
    RigaNonValida,
)
from spesometro_core.normalizzazione import RigaNormalizzata


def prodotto_della_riga(
    prodotto: ProdottoNuovo, riga: RigaNormalizzata
) -> ProdottoNuovo | RigaNonValida:
    """Il prodotto nuovo proposto dal modello, corretto da ciò che la riga dice da sé.

    Una quantità con decimali è in kg (Q19): il prodotto è `peso_variabile`, al kg, senza
    dimensione, qualunque cosa abbia proposto il modello. Se il modello l'ha messo in un gruppo
    esistente non al kg, la riga non è valida (ADR 0014 punto 9). Con quantità intera la
    proposta del modello resta com'è.
    """
    if riga.unita_di_vendita is not UnitaDiVendita.PESO_VARIABILE:
        return prodotto
    if not isinstance(prodotto.gruppo, GruppoNuovo) and prodotto.unita_base is not UnitaBase.KG:
        return RigaNonValida(MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO)
    return replace(
        prodotto,
        unita_di_vendita=UnitaDiVendita.PESO_VARIABILE,
        unita_base=UnitaBase.KG,
        dimensione=None,
        dimensione_stimata=False,
    )
