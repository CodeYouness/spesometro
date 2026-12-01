"""Listino dei modelli e adattamento dello schema ai limiti dei servizi (nessuna rete)."""

import copy
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core.provider.listino import LISTINO, ModelloSenzaListino, costo_usd
from spesometro_core.provider.schema import adatta_schema
from spesometro_core.scontrino import Scontrino, json_schema_scontrino
from spesometro_core.volantino import json_schema_pagina_volantino

PAROLE_NON_AMMESSE = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "default",
    "title",
}


def test_costo_di_haiku_5_5_sotto_i_100k_token() -> None:
    # 100.000 token in ingresso (soglia compresa) a 0,10 $/M e 1 M in uscita a 0,50 $/M
    assert costo_usd("claude-haiku-5-5", 100_000, 1_000_000) == Decimal("0.51")
    assert costo_usd("claude-haiku-5-5", 12_345, 678) == Decimal("0.0015735")


def test_costo_di_haiku_5_5_oltre_i_100k_token_di_prompt_usa_la_tariffa_alta() -> None:
    assert costo_usd("claude-haiku-5-5", 200_000, 10_000) == Decimal("0.125")  # 0,10 + 0,025


def test_il_costo_e_un_decimal_esatto() -> None:
    assert isinstance(costo_usd("claude-haiku-5-5", 1, 1), Decimal)


def test_modello_senza_voce_nel_listino_e_un_errore() -> None:
    with pytest.raises(ModelloSenzaListino, match="modello-sconosciuto"):
        costo_usd("modello-sconosciuto", 1, 1)


def test_il_listino_ha_haiku_5_5() -> None:
    assert LISTINO["claude-haiku-5-5"].uscita_per_mtok == Decimal("0.50")


def _parole(nodo: Any, trovate: set[str] | None = None) -> set[str]:
    """Parole chiave dello schema (non i nomi dei campi sotto `properties`/`$defs`)."""
    trovate = set() if trovate is None else trovate
    if isinstance(nodo, dict):
        for chiave, valore in nodo.items():
            trovate.add(chiave)
            if chiave in ("properties", "$defs"):
                for sotto in valore.values():
                    _parole(sotto, trovate)
            else:
                _parole(valore, trovate)
    elif isinstance(nodo, list):
        for elemento in nodo:
            _parole(elemento, trovate)
    return trovate


def _oggetti(nodo: Any) -> list[dict[str, Any]]:
    trovati: list[dict[str, Any]] = []
    if isinstance(nodo, dict):
        if nodo.get("type") == "object":
            trovati.append(nodo)
        for chiave, valore in nodo.items():
            if chiave in ("properties", "$defs"):
                for sotto in valore.values():
                    trovati += _oggetti(sotto)
            else:
                trovati += _oggetti(valore)
    elif isinstance(nodo, list):
        for elemento in nodo:
            trovati += _oggetti(elemento)
    return trovati


@pytest.mark.parametrize("schema", [json_schema_scontrino(), json_schema_pagina_volantino()])
def test_lo_schema_adattato_non_ha_le_parole_che_i_servizi_rifiutano(schema: dict) -> None:
    adattato = adatta_schema(schema)

    assert not _parole(adattato) & PAROLE_NON_AMMESSE
    oggetti = _oggetti(adattato)
    assert oggetti
    assert all(o["additionalProperties"] is False for o in oggetti)


def test_lo_schema_adattato_tiene_struttura_riferimenti_e_campi() -> None:
    adattato = adatta_schema(json_schema_scontrino())

    assert set(adattato["properties"]) == set(Scontrino.model_fields)
    assert set(adattato["$defs"]) == {"Catena", "RigaScontrino", "ScontoScontrino"}
    assert adattato["$defs"]["Catena"]["enum"] == ["lidl", "eurospin", "coop", "altra"]
    assert adattato["properties"]["data"]["anyOf"][0]["format"] == "date"


def test_adattare_lo_schema_non_modifica_l_originale() -> None:
    originale = json_schema_scontrino()
    copia = copy.deepcopy(originale)

    adatta_schema(originale)

    assert originale == copia


def test_un_campo_che_si_chiama_come_una_parola_chiave_non_viene_tolto() -> None:
    adattato = adatta_schema(
        {"type": "object", "properties": {"title": {"type": "string", "minLength": 1}}}
    )

    assert adattato == {
        "type": "object",
        "properties": {"title": {"type": "string"}},
        "additionalProperties": False,
    }
