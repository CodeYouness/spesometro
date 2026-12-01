"""Cassetta Anthropic sullo scontrino sintetico con riga di sconto: copre il retry per discrepanza.

Il modello, da solo, non sbaglia la somma di questo scontrino (scrive gli sconti con il segno
stampato, che la validazione rifiuta: è un altro caso, del ticket sugli errori). Per provocare la
discrepanza il primo tentativo è quindi alterato dal test: dalla risposta vera si tolgono il segno
meno degli sconti e il buono di 0,50, cioè lo sconto "dimenticato". Il secondo tentativo è invece
tutto vero: l'SDK Anthropic con la conversazione di retry registrata.

Registrazione (una volta, con le chiavi del `.env`; mai in CI):

    uv run --env-file .env pytest packages/core/tests/test_discrepanza_cassetta.py \\
        --record-mode=once
"""

import dataclasses
import json
import os
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.anthropic_provider import ProviderAnthropic
from spesometro_core.provider.base import MotivoArresto, RispostaProvider, Turno

SINTETICI = Path(__file__).parent / "sintetici"


class ProviderConBuonoDimenticato:
    """Delega ad Anthropic; solo la prima risposta è alterata (sconto del buono dimenticato)."""

    def __init__(self, vero: ProviderAnthropic) -> None:
        self.vero = vero
        self.chiamate = 0

    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        risposta = await self.vero.genera(immagini, prompt, schema, turni_precedenti)
        self.chiamate += 1
        if self.chiamate > 1:
            return risposta
        dati = json.loads(risposta.testo_json)
        for riga in dati["righe"]:
            riga["sconto"] = str(abs(Decimal(str(riga.get("sconto", 0)))))
        dati["sconti_scontrino"] = []  # il buono di 0,50 dimenticato
        return dataclasses.replace(risposta, testo_json=json.dumps(dati))


@pytest.mark.vcr
async def test_scontrino_con_sconto_il_retry_per_discrepanza_con_anthropic() -> None:
    attesi = json.loads((SINTETICI / "con_sconto.json").read_text())
    provider = ProviderConBuonoDimenticato(
        ProviderAnthropic(os.environ.get("ANTHROPIC_API_KEY", "chiave-finta"))
    )

    esito = await estrai_scontrino(provider, (SINTETICI / "con_sconto.png").read_bytes())

    assert provider.chiamate == 2
    assert esito.tentativi == 2
    assert esito.motivo_arresto is MotivoArresto.COMPLETA
    assert esito.scontrino.totale == Decimal(attesi["totale"])
    assert esito.discrepanza == Decimal("0")
    assert esito.scontrino.sconti_scontrino[0].importo == Decimal("0.50")
    assert esito.costo_usd > 0
