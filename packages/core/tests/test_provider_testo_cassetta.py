"""Cassette del modello di testo del matching: una per provider, senza immagini.

Prompt `matching-v1` e schema del ticket 03 su righe sintetiche inventate (mai righe di scontrini
reali né del golden set, ADR 0011). Il provider si sceglie come in produzione, da `TEXT_PROVIDER`.

Registrazione (una volta, con le chiavi del `.env`; mai in CI):

    uv run --env-file .env pytest packages/core/tests/test_provider_testo_cassetta.py \\
        --record-mode=once
"""

import os
from decimal import Decimal
from uuid import UUID

import pytest
from spesometro_core.categorie import Categoria
from spesometro_core.enumerazioni import Catena, UnitaBase, UnitaDiVendita
from spesometro_core.matching_modello import (
    VERSIONE_PROMPT_MATCHING,
    CandidatoProdotto,
    DimensioneBase,
    GruppoCandidato,
    GruppoNuovo,
    ProdottoNuovo,
    RigaDaDecidere,
    RigaNonValida,
    SceltaCandidato,
    decidi_righe,
)
from spesometro_core.provider.anthropic_provider import MODELLO_ANTHROPIC
from spesometro_core.provider.mistral_provider import MODELLO_MISTRAL
from spesometro_core.provider.selezione import crea_provider_testo

GRUPPO_LATTE = GruppoCandidato(
    id=UUID("00000000-0000-4000-8000-0000000000a1"),
    nome="latte parzialmente scremato UHT",
    categoria=Categoria.LATTE_E_PANNA,
    unita_base=UnitaBase.L,
)
LATTE = CandidatoProdotto(
    id=UUID("00000000-0000-4000-8000-0000000000b1"),
    nome="Latte parzialmente scremato UHT",
    marca="Prato Verde",
    dimensione=DimensioneBase(Decimal("1"), UnitaBase.L),
    gruppo_id=GRUPPO_LATTE.id,
)

# Righe inventate: un candidato ovvio, un articolo a peso, un prodotto e un gruppo nuovi.
RIGHE = (
    RigaDaDecidere(
        testo_grezzo="LATTE PS UHT PRATO VERDE 1L",
        testo_normalizzato="latte parzialmente scremato uht prato verde 1l",
        catena=Catena.LIDL,
        dimensione=DimensioneBase(Decimal("1"), UnitaBase.L),
        candidati=(LATTE,),
    ),
    RigaDaDecidere(
        testo_grezzo="BANANE",
        testo_normalizzato="banane",
        catena=Catena.LIDL,
        dimensione=None,
    ),
    RigaDaDecidere(
        testo_grezzo="SPAGHETTI N.5 500G",
        testo_normalizzato="spaghetti n 5 500g",
        catena=Catena.LIDL,
        dimensione=DimensioneBase(Decimal("0.5"), UnitaBase.KG),
    ),
)


@pytest.mark.vcr
async def test_righe_sintetiche_decise_da_mistral_senza_immagini() -> None:
    await _decidi_e_verifica("mistral", "MISTRAL_API_KEY", MODELLO_MISTRAL)


@pytest.mark.vcr
async def test_righe_sintetiche_decise_da_anthropic_senza_immagini() -> None:
    await _decidi_e_verifica("anthropic", "ANTHROPIC_API_KEY", MODELLO_ANTHROPIC)


async def _decidi_e_verifica(text_provider: str, variabile_chiave: str, modello: str) -> None:
    provider = crea_provider_testo(
        {
            "TEXT_PROVIDER": text_provider,
            variabile_chiave: os.environ.get(variabile_chiave, "chiave-finta"),
        }
    )

    esito = await decidi_righe(provider, RIGHE, [GRUPPO_LATTE])

    assert esito.modello == modello
    assert esito.versione_prompt == VERSIONE_PROMPT_MATCHING == "matching-v1"
    assert esito.costo_usd > 0
    # Ogni riga della risposta passa la validazione per riga del ticket 03.
    assert not [d for d in esito.decisioni if isinstance(d, RigaNonValida)], esito.decisioni
    latte, banane, spaghetti = esito.decisioni
    assert isinstance(latte, SceltaCandidato)
    assert latte.prodotto_id == LATTE.id
    assert isinstance(banane, ProdottoNuovo)
    assert banane.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
    assert banane.unita_base is UnitaBase.KG
    assert banane.categoria is Categoria.FRUTTA
    assert isinstance(spaghetti, ProdottoNuovo)
    assert spaghetti.categoria is Categoria.PASTA_RISO_E_CEREALI
    assert (spaghetti.dimensione, spaghetti.dimensione_stimata) == (Decimal("0.5"), False)
    assert isinstance(spaghetti.gruppo, GruppoNuovo)
