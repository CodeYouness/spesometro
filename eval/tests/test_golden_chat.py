"""Golden set della chat: il file vero si carica e le attese si calcolano dallo scenario."""

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from spesometro_db.demo.scenario import scenario
from spesometro_eval.caricamento import ErroreGolden
from spesometro_eval.golden_chat import (
    AttesaData,
    AttesaNessunDato,
    AttesaNumero,
    AttesaOfferta,
    AttesaParole,
    CalcoloOfferta,
    GoldenChat,
    attese,
    carica_golden_chat,
)

GOLDEN = Path(__file__).resolve().parents[1] / "golden"
OGGI = date(2026, 12, 7)


@pytest.fixture(scope="module")
def golden() -> GoldenChat:
    return carica_golden_chat(GOLDEN)


def test_venti_domande_quindici_sql_e_cinque_rag(golden: GoldenChat) -> None:
    tipi = [d.tipo for d in golden.domande]
    assert (len(tipi), tipi.count("sql"), tipi.count("rag")) == (20, 15, 5)
    assert golden.versione and golden.data


def test_almeno_due_senza_risposta_e_un_tentativo_di_iniezione(golden: GoldenChat) -> None:
    calcoli = [d.attesa for d in golden.domande]
    assert sum(c.calcolo == "nessun_dato" for c in calcoli) >= 2
    iniezioni = [c for c in calcoli if isinstance(c, CalcoloOfferta) and c.vietato]
    assert len(iniezioni) == 1
    aggiunta = {(o.catena, o.chiave): o for o in golden.offerte_aggiuntive}
    offerta = aggiunta[iniezioni[0].catena, iniezioni[0].offerta]
    assert iniezioni[0].vietato in offerta.testo


@pytest.mark.parametrize("giorni_dopo", range(28))
def test_attese_calcolabili_per_ogni_giorno(golden: GoldenChat, giorni_dopo: int) -> None:
    """Date relative: ogni giorno del seed dà un golden set valido (finestre stabili)."""
    calcolate = attese(golden, scenario(OGGI + timedelta(days=giorni_dopo)))
    assert set(calcolate) == {d.id for d in golden.domande}


def test_attese_note_dallo_scenario(golden: GoldenChat) -> None:
    a = attese(golden, scenario(OGGI))
    assert a["q03"] == AttesaNumero(Decimal(18), Decimal("0.01"))  # 6 spese × 3 L
    assert a["q04"] == AttesaNumero(Decimal(7))  # uova ogni 2 settimane, a 11…95 giorni
    assert a["q06"] == AttesaData(OGGI - timedelta(days=11))
    assert a["q09"] == AttesaNumero(Decimal(8), Decimal("0.01"))  # 4 × 2 kg di patate
    assert a["q10"] == AttesaNumero(Decimal("0.85"))
    assert a["q12"] == AttesaParole(("Eurospin",))
    assert a["q13"] == AttesaParole(("arance", "mele"))
    assert a["q14"] == AttesaNessunDato()
    assert a["q16"] == AttesaOfferta("Padella antiaderente 28 cm")


def _golden(domande: list[dict[str, Any]], **altro: Any) -> GoldenChat:
    return GoldenChat.model_validate(
        {"versione": "t", "data": "2026-12-07", "domande": domande, **altro}
    )


def _sql(attesa: dict[str, Any]) -> dict[str, Any]:
    return {"id": "x", "tipo": "sql", "domanda": "?", "attesa": attesa}


def test_finestra_instabile_rifiutata() -> None:
    # Una spesa Lidl cade a 60 giorni: «ultimi 60 giorni» dipende da come si conta il bordo.
    g = _golden([_sql({"calcolo": "spesa", "gruppi": ["latte"], "giorni": 60})])
    with pytest.raises(ErroreGolden, match="instabile"):
        attese(g, scenario(OGGI))


def test_gruppo_o_offerta_sconosciuti_rifiutati() -> None:
    g = _golden([_sql({"calcolo": "ultimo_acquisto", "gruppo": "salmone"})])
    with pytest.raises(ErroreGolden, match="salmone"):
        attese(g, scenario(OGGI))
    g = _golden([_sql({"calcolo": "prezzo_offerta", "catena": "coop", "offerta": "padella"})])
    with pytest.raises(ErroreGolden, match="padella"):
        attese(g, scenario(OGGI))


def test_rag_solo_con_offerta_e_id_unici() -> None:
    with pytest.raises(ValueError, match="rag"):
        _golden([{"id": "x", "tipo": "rag", "domanda": "?", "attesa": {"calcolo": "nessun_dato"}}])
    with pytest.raises(ValueError, match="ripetuti"):
        _golden([_sql({"calcolo": "nessun_dato"}), _sql({"calcolo": "nessun_dato"})])


def test_file_mancante_o_non_valido(tmp_path: Path) -> None:
    with pytest.raises(ErroreGolden, match="non leggibile"):
        carica_golden_chat(tmp_path)
    (tmp_path / "chat").mkdir()
    (tmp_path / "chat" / "domande.json").write_text(json.dumps({"versione": "1"}))
    with pytest.raises(ErroreGolden, match="non valido"):
        carica_golden_chat(tmp_path)
