"""Estrazione di una pagina di volantino: seam pubblico `estrai_pagina_volantino` con un
`ProviderFinto`. Le immagini sono generate al volo con Pillow: mai pagine reali (ADR 0011).
"""

import io
from decimal import Decimal
from typing import Any

import pytest
from PIL import Image
from spesometro_core.errori_estrazione import OutputNonValido, RifiutoDelModello, RispostaTroncata
from spesometro_core.estrazione_pagina_volantino import (
    PROMPT_PAGINA,
    VERSIONE_PROMPT_PAGINA,
    MotivoScarto,
    estrai_pagina_volantino,
)
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_core.riduzione_immagine import LATO_MAX_PX, PESO_MAX_BYTE, ErroreImmagine
from spesometro_core.volantino import json_schema_pagina_volantino


def _offerta(testo: str, prezzo: str, **altri: Any) -> dict[str, Any]:
    return {"testo_grezzo": testo, "prezzo_confezione": prezzo, "condizione": "nessuna", **altri}


LATTE = _offerta("Latte UHT 1 L", "1.09", confezione_quantita="1", confezione_unita="L")
PASTA = _offerta("Pasta 500 g", "0.79", condizione="carta_fedelta", marca="Esempio")
CAFFE = _offerta("Caffè 250 g", "3.49")
FUORI_LIMITI = _offerta("Aragosta 1 kg", "900.00")  # oltre i 500 € dello schema


def _pagina(larghezza: int = 800, altezza: int = 1000) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (larghezza, altezza), "white").save(buffer, format="PNG")
    return buffer.getvalue()


async def test_pagina_con_offerte_valide_nell_ordine_del_modello() -> None:
    provider = ProviderFinto([risposta_finta({"offerte": [LATTE, PASTA, CAFFE]})])

    esito = await estrai_pagina_volantino(provider, _pagina())

    assert [o.testo_grezzo for o in esito.pagina.offerte] == [
        "Latte UHT 1 L",
        "Pasta 500 g",
        "Caffè 250 g",
    ]
    assert esito.pagina.offerte[0].prezzo_confezione == Decimal("1.09")
    assert esito.scartate == ()
    assert esito.scartate_per_motivo == {}
    assert len(provider.chiamate) == 1


async def test_un_offerta_fuori_dai_limiti_e_scartata_e_le_altre_restano() -> None:
    provider = ProviderFinto([risposta_finta({"offerte": [LATTE, FUORI_LIMITI, CAFFE]})])

    esito = await estrai_pagina_volantino(provider, _pagina())

    assert [o.testo_grezzo for o in esito.pagina.offerte] == ["Latte UHT 1 L", "Caffè 250 g"]
    assert len(esito.scartate) == 1
    scartata = esito.scartate[0]
    assert scartata.motivo is MotivoScarto.NON_VALIDA
    assert scartata.testo_grezzo == "Aragosta 1 kg"
    assert [(v.percorso, v.codice) for v in scartata.violazioni] == [
        ("prezzo_confezione", "less_than_equal")
    ]


async def test_i_conteggi_delle_scartate_sono_per_motivo() -> None:
    non_valida_senza_testo = {"prezzo_confezione": "1.00", "condizione": "nessuna"}
    provider = ProviderFinto(
        [risposta_finta({"offerte": [FUORI_LIMITI, LATTE, non_valida_senza_testo, "non un dict"]})]
    )

    esito = await estrai_pagina_volantino(provider, _pagina())

    assert esito.scartate_per_motivo == {MotivoScarto.NON_VALIDA: 3}
    assert [s.testo_grezzo for s in esito.scartate] == ["Aragosta 1 kg", None, None]
    assert len(esito.pagina.offerte) == 1


def test_il_motivo_prezzi_incoerenti_esiste_per_il_ticket_del_controllo_dei_prezzi() -> None:
    assert MotivoScarto.PREZZI_INCOERENTI == "prezzi_incoerenti"
    assert MotivoScarto.NON_VALIDA == "non_valida"


async def test_le_scartate_non_espongono_valori_nelle_rappresentazioni() -> None:
    sospetta = _offerta("Aragosta 1 kg", "987.65", marca="MarcaSegreta")
    provider = ProviderFinto([risposta_finta({"offerte": [sospetta]})])

    esito = await estrai_pagina_volantino(provider, _pagina())

    for testo in (repr(esito.scartate), repr(esito.scartate[0]), str(esito.scartate[0])):
        assert "987.65" not in testo
        assert "MarcaSegreta" not in testo
        assert "Aragosta" not in testo


async def test_pagina_senza_offerte_da_un_risultato_vuoto() -> None:
    esito = await estrai_pagina_volantino(
        ProviderFinto([risposta_finta({"offerte": []})]), _pagina()
    )

    assert esito.pagina.offerte == []
    assert esito.scartate == ()


@pytest.mark.parametrize(
    ("testo", "violazione"),
    [
        ("non è json {", ("", "json_invalid")),
        ("[1, 2]", ("", "model_type")),
        ('{"altro": []}', ("offerte", "missing")),
        ('{"offerte": "niente"}', ("offerte", "list_type")),
        ('{"offerte": null}', ("offerte", "list_type")),
    ],
)
async def test_json_illeggibile_o_struttura_sbagliata_e_output_non_valido(
    testo: str, violazione: tuple[str, str]
) -> None:
    with pytest.raises(OutputNonValido) as errore:
        await estrai_pagina_volantino(ProviderFinto([risposta_finta(testo)]), _pagina())

    assert [(v.percorso, v.codice) for v in errore.value.violazioni] == [violazione]
    assert errore.value.tentativi == 1
    assert errore.value.costo_usd > 0


async def test_output_non_valido_porta_il_json_grezzo_non_redatto() -> None:
    testo = '{"altro": "ordine 4111 1111 1111 1111"}'

    with pytest.raises(OutputNonValido) as errore:
        await estrai_pagina_volantino(ProviderFinto([risposta_finta(testo)]), _pagina())

    assert errore.value.json_grezzo == {"altro": "ordine 4111 1111 1111 1111"}


async def test_rifiuto_anche_se_il_testo_si_legge() -> None:
    risposta = risposta_finta({"offerte": [LATTE]}, motivo_arresto=MotivoArresto.RIFIUTO)

    with pytest.raises(RifiutoDelModello) as errore:
        await estrai_pagina_volantino(ProviderFinto([risposta]), _pagina())

    assert errore.value.tentativi == 1


async def test_troncata_anche_se_il_testo_si_legge() -> None:
    risposta = risposta_finta({"offerte": [LATTE]}, motivo_arresto=MotivoArresto.TRONCATA)

    with pytest.raises(RispostaTroncata) as errore:
        await estrai_pagina_volantino(ProviderFinto([risposta]), _pagina())

    assert errore.value.json_grezzo == {"offerte": [LATTE]}


async def test_un_file_che_non_e_un_immagine_non_chiama_il_provider() -> None:
    provider = ProviderFinto([])

    with pytest.raises(ErroreImmagine):
        await estrai_pagina_volantino(provider, b"%PDF-1.7 non sono pixel")

    assert provider.chiamate == []


async def test_il_provider_riceve_un_immagine_sola_entro_i_limiti_il_prompt_e_lo_schema() -> None:
    provider = ProviderFinto([risposta_finta({"offerte": []})])

    await estrai_pagina_volantino(provider, _pagina(larghezza=1706, altezza=2000))

    (chiamata,) = provider.chiamate
    assert len(chiamata.immagini) == 1
    (jpeg,) = chiamata.immagini
    immagine = Image.open(io.BytesIO(jpeg))
    assert immagine.format == "JPEG"
    assert max(immagine.size) <= LATO_MAX_PX
    assert len(jpeg) <= PESO_MAX_BYTE
    assert chiamata.prompt == PROMPT_PAGINA
    assert chiamata.schema == json_schema_pagina_volantino()
    assert chiamata.turni_precedenti == ()


async def test_l_esito_porta_costo_tempo_modello_arresto_e_versione_del_prompt() -> None:
    provider = ProviderFinto([risposta_finta({"offerte": [LATTE]}, modello="claude-haiku-5-5")])

    esito = await estrai_pagina_volantino(provider, _pagina())

    assert esito.modello == "claude-haiku-5-5"
    assert esito.versione_prompt == VERSIONE_PROMPT_PAGINA == "volantino-v1"
    assert esito.costo_usd > 0
    assert esito.tempo_s >= 0
    assert esito.motivo_arresto is MotivoArresto.COMPLETA
