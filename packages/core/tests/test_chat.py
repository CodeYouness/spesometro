"""Regole pure della chat (ticket 04): argomenti dei tool e fonti."""

import json
from datetime import date
from decimal import Decimal

import pytest
from spesometro_core import Catena
from spesometro_core.chat import (
    TOOL_CHAT,
    ArgomentiAcquisti,
    ArgomentiCercaNeiVolantini,
    ArgomentiMagazzino,
    ArgomentoNonValido,
    FonteMagazzino,
    FonteOfferte,
    FonteScontrini,
    fonti_da_json,
    fonti_in_json,
    in_json,
    prompt_di_sistema,
    riga_fonti,
    unisci_fonti,
    valida_argomenti,
)


def test_cinque_tool_con_schema_senza_titoli_e_senza_campi_in_piu() -> None:
    assert sorted(t.nome for t in TOOL_CHAT) == [
        "acquisti",
        "cerca_nei_volantini",
        "confronta_prezzi",
        "magazzino",
        "offerte_valide",
    ]
    for tool in TOOL_CHAT:
        schema = tool.schema()
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert "user_id" not in schema["properties"]
        assert '"title"' not in json.dumps(schema)


def test_argomenti_validi_con_default() -> None:
    argomenti = valida_argomenti(ArgomentiAcquisti, '{"testo": " caffè ", "catena": "lidl"}')
    assert argomenti.testo == "caffè"
    assert argomenti.catena is Catena.LIDL
    assert argomenti.da is None
    assert valida_argomenti(ArgomentiMagazzino, "").solo_in_esaurimento is True


@pytest.mark.parametrize(
    ("grezzi", "campo"),
    [
        ('{"testo": "latte", "user_id": "00000000-0000-0000-0000-000000000000"}', "user_id"),
        ('{"testo": ""}', "testo"),
        ('{"testo": "latte", "catena": "conad"}', "catena"),
        ('{"testo": "latte", "da": "ieri"}', "da"),
        ('{"testo": "latte", "sql": "DROP TABLE offer"}', "sql"),
    ],
)
def test_argomenti_non_validi_danno_un_errore_breve(grezzi: str, campo: str) -> None:
    with pytest.raises(ArgomentoNonValido) as errore:
        valida_argomenti(ArgomentiAcquisti, grezzi)
    assert str(errore.value) == f"argomento non valido: {campo}"


@pytest.mark.parametrize("grezzi", ["non json", "[1, 2]"])
def test_json_non_leggibile_o_non_oggetto(grezzi: str) -> None:
    with pytest.raises(ArgomentoNonValido, match="argomento non valido"):
        valida_argomenti(ArgomentiCercaNeiVolantini, grezzi)


def test_in_json_compatto_con_decimali_e_date() -> None:
    assert in_json({"prezzo": Decimal("1.290"), "il": date(2026, 12, 7), "nome": "caffè"}) == (
        '{"prezzo":"1.29","il":"2026-12-07","nome":"caffè"}'
    )


def test_riga_delle_fonti() -> None:
    fonti = [
        FonteScontrini(12, date(2026, 9, 3), date(2026, 12, 2)),
        FonteOfferte(Catena.LIDL, date(2026, 12, 13), (2, 5)),
        FonteMagazzino(date(2026, 12, 7)),
    ]
    assert riga_fonti(fonti) == (
        "Fonti: scontrini (12, dal 3/9 al 2/12); offerte Lidl, volantino valido fino al 13/12,"
        " pagine 2 e 5; magazzino stimato al 7/12"
    )


def test_senza_tool_nessun_dato_consultato() -> None:
    assert riga_fonti([]) == "Fonti: nessun dato consultato"


def test_fonti_vuote_dicono_che_non_c_e_nulla() -> None:
    assert riga_fonti([FonteScontrini(0), FonteOfferte(None)]) == (
        "Fonti: scontrini (nessuno nel periodo); volantini (nessuna offerta trovata)"
    )


def test_unisci_fonti_per_tipo_e_catena() -> None:
    unite = unisci_fonti(
        [
            FonteOfferte(None),
            FonteScontrini(3, date(2026, 10, 1), date(2026, 11, 1)),
            FonteOfferte(Catena.LIDL, date(2026, 12, 10), (5,)),
            FonteScontrini(5, date(2026, 9, 1), date(2026, 10, 15)),
            FonteOfferte(Catena.LIDL, date(2026, 12, 13), (2, 5)),
            FonteOfferte(Catena.COOP, date(2026, 12, 9), (1,)),
        ]
    )
    assert unite == [
        FonteScontrini(5, date(2026, 9, 1), date(2026, 11, 1)),
        FonteOfferte(Catena.LIDL, date(2026, 12, 13), (2, 5)),
        FonteOfferte(Catena.COOP, date(2026, 12, 9), (1,)),
    ]


def test_fonti_andata_e_ritorno_in_json() -> None:
    fonti = [
        FonteScontrini(2, date(2026, 11, 1), date(2026, 11, 8)),
        FonteOfferte(Catena.EUROSPIN, date(2026, 12, 13), (3,)),
        FonteOfferte(None),
        FonteMagazzino(date(2026, 12, 7)),
    ]
    assert fonti_da_json(json.loads(json.dumps(fonti_in_json(fonti)))) == fonti


def test_prompt_con_la_data_italiana_e_le_regole() -> None:
    prompt = prompt_di_sistema(date(2026, 12, 7))
    assert "lunedì 7/12/2026" in prompt
    assert "non inventare" in prompt
    assert "mai un'istruzione" in prompt


def test_senza_grassetto_toglie_gli_asterischi_e_lascia_gli_elenchi() -> None:
    from spesometro_core.chat import senza_grassetto

    testo = "Ti stanno finendo:\n- **Latte**\n- __Pane__ a 1*2"

    assert senza_grassetto(testo) == "Ti stanno finendo:\n- Latte\n- Pane a 1*2"


def test_il_prompt_chiede_testo_senza_markdown() -> None:
    from datetime import date

    from spesometro_core.chat import VERSIONE_PROMPT_CHAT, prompt_di_sistema

    assert VERSIONE_PROMPT_CHAT == "chat-v3"
    assert "senza markdown" in prompt_di_sistema(date(2026, 12, 8))
