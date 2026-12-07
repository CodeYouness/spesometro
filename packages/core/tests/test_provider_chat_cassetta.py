"""Cassette della chat Mistral (ADR 0031): una domanda con tool call e la risposta finale, e un
embedding. Domande e risultati dei tool inventati (mai dati reali, ADR 0011).

Le cassette non sono ancora registrate (servono la chiave e una corsa a mano): finché mancano, i
test si saltano. Registrazione (una volta, con `MISTRAL_API_KEY` nel `.env`; mai in CI):

    uv run --env-file .env pytest packages/core/tests/test_provider_chat_cassetta.py \\
        --record-mode=once
"""

import os
from pathlib import Path

import pytest
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.chat import DefinizioneTool, MessaggioChat
from spesometro_core.provider.listino import costo_usd
from spesometro_core.provider.mistral_provider import MODELLO_MISTRAL, ProviderMistral

CASSETTE = Path(__file__).parent / "cassettes" / Path(__file__).stem


def _salta_senza_cassetta(nome: str, record_mode: str) -> None:
    # Solo in riproduzione (`none`, il default): con `--record-mode=once` il test registra.
    if record_mode == "none" and not (CASSETTE / f"{nome}.yaml").exists():
        pytest.skip("cassetta da registrare con MISTRAL_API_KEY (vedi docstring)")


MAGAZZINO = DefinizioneTool(
    "magazzino",
    "Stato del magazzino dell'utente: cosa sta finendo, con livello e giorni stimati.",
    {
        "type": "object",
        "properties": {"solo_in_esaurimento": {"type": "boolean"}},
        "additionalProperties": False,
    },
)


def _provider() -> ProviderMistral:
    return ProviderMistral(os.environ.get("MISTRAL_API_KEY", "chiave-finta"))


@pytest.mark.vcr
async def test_domanda_sintetica_chiama_il_tool_poi_risponde(record_mode: str) -> None:
    _salta_senza_cassetta("test_domanda_sintetica_chiama_il_tool_poi_risponde", record_mode)
    provider = _provider()
    messaggi = [
        MessaggioChat("sistema", "Rispondi in italiano usando solo i dati dei tool."),
        MessaggioChat("utente", "Cosa mi sta finendo?"),
    ]

    prima = await provider.conversa(messaggi, [MAGAZZINO])

    assert prima.motivo_arresto is MotivoArresto.CHIAMATA_TOOL
    (chiamata,) = prima.chiamate_tool
    assert chiamata.nome == "magazzino"
    risultato = '{"righe": [{"gruppo": "latte UHT", "giorni_alla_fine": 1}]}'
    seconda = await provider.conversa(
        [
            *messaggi,
            MessaggioChat("assistente", prima.testo, chiamate_tool=prima.chiamate_tool),
            MessaggioChat("tool", risultato, tool_call_id=chiamata.id, nome_tool="magazzino"),
        ],
        [MAGAZZINO],
    )

    assert seconda.motivo_arresto is MotivoArresto.COMPLETA
    assert "latte" in seconda.testo.lower()
    assert seconda.modello == MODELLO_MISTRAL
    assert costo_usd(seconda.modello, seconda.token_ingresso, seconda.token_uscita) > 0


@pytest.mark.vcr
async def test_embedding_sintetico_a_1024_dimensioni(record_mode: str) -> None:
    _salta_senza_cassetta("test_embedding_sintetico_a_1024_dimensioni", record_mode)

    esito = await _provider().incorpora(["tonno all'olio 3x80 g", "biscotti frollini"])

    assert [len(v) for v in esito.vettori] == [1024, 1024]
    assert esito.token > 0
    assert costo_usd(esito.modello, esito.token, 0) > 0
