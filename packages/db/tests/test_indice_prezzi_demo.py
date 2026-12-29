"""L'indice dei prezzi ritrova un rincaro noto messo nello scenario della demo (ADR 0043)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core import LivelloConfidenza, UnitaDiVendita
from spesometro_core.indice_prezzi import (
    AndamentoPrezzi,
    ProdottoComprato,
    RigaComprata,
    andamento_prezzi,
)
from spesometro_db.demo.scenario import scenario

OGGI = date(2026, 12, 28)
# I prezzi della demo oscillano di ±2% a riga: la mediana ne lascia meno di un punto.
TOLLERANZA = Decimal("0.01")


def _righe(rincaro: Decimal) -> list[RigaComprata]:
    """Gli acquisti della demo, con `rincaro` applicato alle ultime 8 settimane."""
    s = scenario(OGGI)
    gruppi = {g.id: g for g in s.gruppi}
    prodotti = {
        p.id: ProdottoComprato(
            product_id=p.id,
            nome=p.nome,
            a_peso=p.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE,
            non_rivisto=False,
            group_id=p.group_id,
            nome_gruppo=gruppi[p.group_id].nome,
            categoria=gruppi[p.group_id].categoria.value,
        )
        for p in s.prodotti
    }
    return [
        RigaComprata(
            giorno=sc.data_ora.date(),
            catena=sc.catena,
            quantita=r.quantita,
            prezzo=r.prezzo
            * (1 + (rincaro if sc.data_ora.date() > OGGI - timedelta(days=56) else 0)),
            sconto=r.sconto,
            prodotto=prodotti[r.product_id],
        )
        for sc in s.scontrini
        for r in sc.righe
    ]


@pytest.mark.parametrize("rincaro", [Decimal(0), Decimal("0.04"), Decimal("-0.06")])
def test_un_rincaro_noto_si_ritrova(rincaro: Decimal) -> None:
    andamento = andamento_prezzi(_righe(rincaro), oggi=OGGI)

    assert isinstance(andamento, AndamentoPrezzi)
    assert andamento.indice is not None
    assert abs(andamento.indice.paniere.variazione - rincaro) < TOLLERANZA
    assert andamento.indice.livello_confidenza is LivelloConfidenza.ALTA
    assert andamento.da_controllare == ()
    assert andamento.indice_senza_stagione is not None
