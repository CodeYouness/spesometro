"""Cassetta Mistral sullo scontrino sintetico semplice: stesso test di Anthropic, cambia solo
`VISION_PROVIDER`.

Registrazione (una volta, con le chiavi del `.env`; mai in CI):

    uv run --env-file .env pytest \\
        packages/core/tests/test_estrazione_scontrino_cassetta_mistral.py --record-mode=once
"""

import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.mistral_provider import MODELLO_MISTRAL
from spesometro_core.provider.selezione import crea_provider

SINTETICI = Path(__file__).parent / "sintetici"


@pytest.mark.vcr
async def test_scontrino_sintetico_semplice_estratto_con_mistral() -> None:
    attesi = json.loads((SINTETICI / "semplice.json").read_text())
    provider = crea_provider(
        {
            "VISION_PROVIDER": "mistral",
            "MISTRAL_API_KEY": os.environ.get("MISTRAL_API_KEY", "chiave-finta"),
        }
    )

    esito = await estrai_scontrino(provider, (SINTETICI / "semplice.png").read_bytes())

    assert esito.modello == MODELLO_MISTRAL
    assert esito.motivo_arresto is MotivoArresto.COMPLETA
    assert esito.scontrino.catena == "lidl"
    assert esito.scontrino.totale == Decimal(attesi["totale"])
    righe = esito.scontrino.righe
    assert len(righe) == len(attesi["righe"])
    for riga, attesa in zip(righe, attesi["righe"], strict=True):
        assert riga.testo_grezzo.startswith(attesa["testo_grezzo"])
        assert riga.quantita == Decimal(attesa["quantita"])
    # Mistral legge il prezzo unitario invece del totale di riga dove la quantità è maggiore di 1:
    # l'estrazione è valida ma la somma non torna. Lo vede la discrepanza (guardrail del ticket 03);
    # non si cambia il prompt per un provider solo (decisione sui numeri del report, ticket 08).
    assert esito.scontrino.righe[2].prezzo == Decimal(attesi["righe"][2]["prezzo"])
    assert esito.discrepanza == Decimal("-3.73")
    # Il costo usa il listino Mistral (se mancasse la voce, `estrai_scontrino` solleverebbe).
    assert 0 < esito.costo_usd < Decimal("0.01")
