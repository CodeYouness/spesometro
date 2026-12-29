"""I modelli del worker contano ciò che spendono nell'esecuzione del `Job` (S5-12)."""

import asyncio
from decimal import Decimal

import pytest
from spesometro_core.provider.finto import IncorporatoreFinto, ProviderFinto, risposta_finta
from spesometro_core.provider.listino import costo_usd
from spesometro_db.coda import misura_esecuzione, spesa_esecuzione
from spesometro_web.spesa_modelli import IncorporatoreContato, ProviderContato

UNA = costo_usd("claude-haiku-5-5", 1000, 500)


def _risposta(**altro):
    return risposta_finta({}, token_ingresso=1000, token_uscita=500, **altro)


async def test_contano_le_chiamate_riuscite_anche_se_una_in_parallelo_fallisce() -> None:
    finto = ProviderFinto([_risposta(), ConnectionError("rete"), _risposta()])
    provider = ProviderContato(finto)
    with misura_esecuzione():
        esiti = await asyncio.gather(
            *(provider.genera([], "prompt", {}) for _ in range(3)), return_exceptions=True
        )
        assert spesa_esecuzione() == 2 * UNA
    assert [type(e) for e in esiti].count(ConnectionError) == 1
    assert provider.modello == finto.modello


async def test_ogni_esecuzione_riparte_da_zero() -> None:
    provider = ProviderContato(ProviderFinto([_risposta(), _risposta()]))
    for _ in range(2):
        with misura_esecuzione():
            await provider.genera([], "prompt", {})
            assert spesa_esecuzione() == UNA
    assert spesa_esecuzione() == Decimal(0)


async def test_un_modello_fuori_listino_lo_segnala_chi_calcola_il_costo() -> None:
    provider = ProviderContato(ProviderFinto([_risposta(modello="sconosciuto")]))
    with misura_esecuzione():
        assert (await provider.genera([], "prompt", {})).modello == "sconosciuto"
        assert spesa_esecuzione() == 0


@pytest.mark.parametrize("testi", [["latte"], ["latte", "pane"]])
async def test_anche_gli_embedding(testi: list[str]) -> None:
    finto = IncorporatoreFinto()
    incorporatore = IncorporatoreContato(finto)
    with misura_esecuzione():
        esito = await incorporatore.incorpora(testi)
        assert spesa_esecuzione() == costo_usd(esito.modello, esito.token, 0) > 0
    assert incorporatore.modello_embedding == finto.modello_embedding
