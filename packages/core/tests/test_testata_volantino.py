"""Testata del volantino: conferma, insegna Coop, costo stimato."""

import io
from datetime import date
from decimal import Decimal

import pytest
from PIL import Image
from spesometro_core import Catena, TipoVolantino
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_core.testata_volantino import (
    MESSAGGIO_CATENA_FUORI,
    MESSAGGIO_CATENA_MANCANTE,
    MESSAGGIO_VALIDITA_INVERTITA,
    MESSAGGIO_VALIDITA_MANCANTE,
    VERSIONE_PROMPT_TESTATA,
    TestataConfermata,
    TestataProposta,
    costo_stimato,
    incluso_proposto,
    leggi_conferma,
    proponi_testata,
)


def _conferma(**campi: object) -> TestataConfermata | str:
    base: dict[str, object] = {
        "catena": "lidl",
        "insegna": "",
        "validita_da": "2026-12-01",
        "validita_a": "2026-12-07",
        "tipo": "",
        "incluso": True,
        "url_origine": "",
    }
    return leggi_conferma(**(base | campi))  # type: ignore[arg-type]


def test_conferma_completa_con_tipo_di_default_settimanale_e_campi_vuoti_a_none() -> None:
    assert _conferma(url_origine="  ") == TestataConfermata(
        catena=Catena.LIDL,
        insegna=None,
        validita_da=date(2026, 12, 1),
        validita_a=date(2026, 12, 7),
        tipo=TipoVolantino.SETTIMANALE,
        incluso=True,
        url_origine=None,
    )


def test_catalogo_insegna_e_url_passano() -> None:
    testata = _conferma(
        catena="coop", insegna=" Coop Alleanza 3.0 ", tipo="catalogo", url_origine="https://x.it/v"
    )
    assert isinstance(testata, TestataConfermata)
    assert (testata.tipo, testata.insegna, testata.url_origine) == (
        TipoVolantino.CATALOGO,
        "Coop Alleanza 3.0",
        "https://x.it/v",
    )


@pytest.mark.parametrize(
    ("campi", "messaggio"),
    [
        ({"catena": ""}, MESSAGGIO_CATENA_MANCANTE),
        ({"catena": "altra"}, MESSAGGIO_CATENA_FUORI),
        ({"catena": "esselunga"}, MESSAGGIO_CATENA_FUORI),
        ({"validita_da": ""}, MESSAGGIO_VALIDITA_MANCANTE),
        ({"validita_a": "7/12"}, MESSAGGIO_VALIDITA_MANCANTE),
        ({"validita_da": "2026-12-08"}, MESSAGGIO_VALIDITA_INVERTITA),
    ],
)
def test_conferma_respinta_col_motivo(campi: dict[str, object], messaggio: str) -> None:
    assert _conferma(**campi) == messaggio


def test_validita_di_un_solo_giorno_ammessa() -> None:
    assert isinstance(_conferma(validita_da="2026-12-07"), TestataConfermata)


@pytest.mark.parametrize(
    ("catena", "insegna", "atteso"),
    [
        (Catena.COOP, "Coop Alleanza 3.0", True),
        (Catena.COOP, "coop alleanza  3.0", True),
        (Catena.COOP, "Master Coop Alleanza 3.0", True),
        (Catena.COOP, "Coop Master Alleanza 3.0", True),
        (Catena.COOP, "Ipercoop", False),
        (Catena.COOP, "Ipercoop Alleanza 3.0", False),
        (Catena.COOP, "Coop Lombardia", False),
        (Catena.COOP, None, True),
        (Catena.LIDL, "Lidl Italia", True),
        (None, None, True),
    ],
)
def test_incluso_proposto_falso_solo_per_un_altra_insegna_coop(
    catena: Catena | None, insegna: str | None, atteso: bool
) -> None:
    assert incluso_proposto(catena, insegna) is atteso


def test_costo_stimato_e_pagine_per_costo_medio() -> None:
    assert costo_stimato(22) == Decimal("0.066")  # misura del 3/12: 0,0613 USD per 22 pagine
    assert costo_stimato(0) == 0


# --- Proposta del modello -------------------------------------------------------------------


def _pagina() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (300, 420), (250, 200, 0)).save(buffer, format="PNG")
    return buffer.getvalue()


async def test_testata_proposta_letta_dalla_risposta() -> None:
    provider = ProviderFinto(
        [
            risposta_finta(
                {
                    "catena": "coop",
                    "insegna": "Coop Alleanza 3.0",
                    "validita_da": "2026-12-04",
                    "validita_a": "2026-12-17",
                    "tipo": "settimanale",
                }
            )
        ]
    )
    esito = await proponi_testata(provider, _pagina())
    assert esito.testata == TestataProposta(
        catena=Catena.COOP,
        insegna="Coop Alleanza 3.0",
        validita_da=date(2026, 12, 4),
        validita_a=date(2026, 12, 17),
        tipo=TipoVolantino.SETTIMANALE,
    )
    assert esito.versione_prompt == VERSIONE_PROMPT_TESTATA
    assert esito.costo_usd > 0
    [chiamata] = provider.chiamate
    assert len(chiamata.immagini) == 1


@pytest.mark.parametrize(
    "risposta",
    [
        risposta_finta("non json"),
        risposta_finta({"catena": "esselunga"}),
        risposta_finta({"catena": "lidl"}, motivo_arresto=MotivoArresto.RIFIUTO),
        risposta_finta('{"catena": "li', motivo_arresto=MotivoArresto.TRONCATA),
    ],
)
async def test_risposta_non_valida_da_testata_vuota_col_costo(risposta: object) -> None:
    esito = await proponi_testata(ProviderFinto([risposta]), _pagina())  # type: ignore[list-item]
    assert esito.testata is None
    assert esito.costo_usd > 0
