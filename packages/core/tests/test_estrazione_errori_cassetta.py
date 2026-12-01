"""Errori del servizio sull'SDK vero (Anthropic): i retry sono dell'SDK, non scritti a mano.

La cassetta 429 -> 200 non è registrata dal vivo (un 429 non si provoca a comando): è la cassetta
della risposta riuscita con davanti, a mano, un 429 con `retry-after-ms: 1`. I 429 esauriti si
provano con `httpx2_mock`, perché una cassetta non li può produrre (servirebbe una cassetta per
ogni numero di retry).
"""

import json
from decimal import Decimal
from pathlib import Path

import anthropic
import pytest
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.anthropic_provider import MAX_RETRY, ProviderAnthropic
from spesometro_core.provider.base import MotivoArresto

SINTETICI = Path(__file__).parent / "sintetici"
FOTO = (SINTETICI / "semplice.png").read_bytes()
CORPO_429 = {"type": "error", "error": {"type": "rate_limit_error", "message": "Rate limited"}}


@pytest.mark.vcr
async def test_429_poi_200_da_un_estrazione_riuscita() -> None:
    attesi = json.loads((SINTETICI / "semplice.json").read_text())
    provider = ProviderAnthropic("chiave-finta")

    esito = await estrai_scontrino(provider, FOTO)

    assert esito.scontrino.totale == Decimal(attesi["totale"])
    assert esito.motivo_arresto is MotivoArresto.COMPLETA
    assert esito.tentativi == 1  # i tentativi sono del modello; il retry dell'SDK non conta


async def test_429_esauriti_arrivano_a_chi_chiama_come_errore_dell_sdk(httpx2_mock) -> None:  # type: ignore[no-untyped-def]
    for _ in range(MAX_RETRY + 1):
        httpx2_mock.add_response(status_code=429, headers={"retry-after-ms": "1"}, json=CORPO_429)
    provider = ProviderAnthropic("chiave-finta")

    with pytest.raises(anthropic.RateLimitError):
        await estrai_scontrino(provider, FOTO)

    assert len(httpx2_mock.get_requests()) == MAX_RETRY + 1


async def test_errore_5xx_dopo_i_retry_arriva_a_chi_chiama_come_errore_dell_sdk(
    httpx2_mock,
) -> None:  # type: ignore[no-untyped-def]
    for _ in range(MAX_RETRY + 1):
        httpx2_mock.add_response(
            status_code=500,
            headers={"retry-after-ms": "1"},
            json={"type": "error", "error": {"type": "api_error", "message": "boom"}},
        )
    provider = ProviderAnthropic("chiave-finta")

    with pytest.raises(anthropic.InternalServerError):
        await estrai_scontrino(provider, FOTO)
