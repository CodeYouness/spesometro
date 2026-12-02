"""Cassetta Anthropic sulla pagina di volantino sintetica: l'SDK vero, la rete registrata.

Una sola cassetta copre l'estrazione riuscita e lo scarto per prezzi incoerenti (ADR 0018): la
pagina ha 4 offerte e i biscotti hanno un prezzo al kg che non torna con la confezione.

Registrazione (una volta, con le chiavi del `.env`; mai in CI):

    uv run --env-file .env pytest \\
        packages/core/tests/test_estrazione_pagina_volantino_cassetta.py --record-mode=once
"""

import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_core.estrazione_pagina_volantino import MotivoScarto, estrai_pagina_volantino
from spesometro_core.provider.anthropic_provider import MODELLO_ANTHROPIC, ProviderAnthropic
from spesometro_core.provider.base import MotivoArresto

SINTETICI = Path(__file__).parent / "sintetici"


@pytest.mark.vcr
async def test_pagina_sintetica_tre_offerte_lette_e_una_scartata_per_prezzi_incoerenti() -> None:
    attesi = json.loads((SINTETICI / "pagina_volantino.json").read_text())["offerte"]
    provider = ProviderAnthropic(os.environ.get("ANTHROPIC_API_KEY", "chiave-finta"))

    esito = await estrai_pagina_volantino(
        provider, (SINTETICI / "pagina_volantino.png").read_bytes()
    )

    assert esito.modello == MODELLO_ANTHROPIC
    assert esito.motivo_arresto is MotivoArresto.COMPLETA
    assert esito.costo_usd > 0
    # Le tre offerte coerenti passano, nell'ordine della pagina, coi prezzi stampati.
    coerenti = [o for o in attesi if o["coerente"]]
    assert [o.prezzo_confezione for o in esito.pagina.offerte] == [
        Decimal(o["prezzo"].replace(",", ".")) for o in coerenti
    ]
    for offerta, attesa in zip(esito.pagina.offerte, coerenti, strict=True):
        assert attesa["nome"] in offerta.testo_grezzo.upper()
    # I biscotti hanno 4,90 EUR/kg per 750 g a 1,49 EUR: scartati, non corretti.
    assert esito.scartate_per_motivo == {MotivoScarto.PREZZI_INCOERENTI: 1}
    (scartata,) = esito.scartate
    assert "BISCOTTI" in (scartata.testo_grezzo or "").upper()
