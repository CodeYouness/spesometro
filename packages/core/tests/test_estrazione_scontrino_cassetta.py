"""Cassetta Anthropic sullo scontrino sintetico semplice: l'SDK vero, la rete registrata.

Registrazione (una volta, con le chiavi del `.env`; mai in CI):

    uv run --env-file .env pytest packages/core/tests/test_estrazione_scontrino_cassetta.py \\
        --record-mode=once
"""

import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.anthropic_provider import MODELLO_ANTHROPIC, ProviderAnthropic
from spesometro_core.provider.base import MotivoArresto

SINTETICI = Path(__file__).parent / "sintetici"


@pytest.mark.vcr
async def test_scontrino_sintetico_semplice_estratto_con_anthropic() -> None:
    attesi = json.loads((SINTETICI / "semplice.json").read_text())
    provider = ProviderAnthropic(os.environ.get("ANTHROPIC_API_KEY", "chiave-finta"))

    esito = await estrai_scontrino(provider, (SINTETICI / "semplice.png").read_bytes())

    assert esito.modello == MODELLO_ANTHROPIC
    assert esito.motivo_arresto is MotivoArresto.COMPLETA
    assert esito.tentativi == 1
    assert esito.scontrino.catena == "lidl"
    assert esito.scontrino.totale == Decimal(attesi["totale"])
    # Il modello può accodare al testo la riga di dettaglio ("2 x 1,29"): si confronta il resto.
    righe = esito.scontrino.righe
    assert len(righe) == len(attesi["righe"])
    for riga, attesa in zip(righe, attesi["righe"], strict=True):
        assert riga.testo_grezzo.startswith(attesa["testo_grezzo"])
        assert riga.quantita == Decimal(attesa["quantita"])
        assert riga.prezzo == Decimal(attesa["prezzo"])
    assert esito.discrepanza == Decimal("0")
    assert esito.conteggi_redazione == {}
    assert esito.costo_usd > 0


@pytest.mark.vcr
async def test_scontrino_sintetico_lungo_letto_per_intero_con_anthropic() -> None:
    attesi = json.loads((SINTETICI / "lungo.json").read_text())
    provider = ProviderAnthropic(os.environ.get("ANTHROPIC_API_KEY", "chiave-finta"))

    esito = await estrai_scontrino(provider, (SINTETICI / "lungo.png").read_bytes())

    assert esito.motivo_arresto is MotivoArresto.COMPLETA
    assert esito.scontrino.totale == Decimal(attesi["totale"])
    # Le righe a cavallo delle due fette valgono una volta sola: i numeri #NN sono tutti e in fila.
    numeri = [r.testo_grezzo.split("#")[1][:2] for r in esito.scontrino.righe]
    assert numeri == [f"{i:02d}" for i in range(1, len(attesi["righe"]) + 1)]
    assert esito.discrepanza == Decimal("0")
