"""Pagina di preparazione: campi dalla proposta e messaggi (puri, in CI)."""

import uuid

from spesometro_core import Catena
from spesometro_core.testata_volantino import TestataConfermata
from spesometro_db.volantini import PreparazioneLetta
from spesometro_web.volantini.pagina_preparazione import ModuloTestata, messaggio_preparazione


def test_modulo_vuoto_senza_proposta_con_incluso_vero_e_settimanale() -> None:
    modulo = ModuloTestata.dalla_proposta(None)
    assert (modulo.catena, modulo.validita_da, modulo.tipo, modulo.incluso) == (
        "",
        "",
        "settimanale",
        True,
    )


def test_modulo_dalla_proposta_coop_alleanza_resta_incluso() -> None:
    modulo = ModuloTestata.dalla_proposta(
        {"catena": "coop", "insegna": "Coop Alleanza 3.0", "validita_da": "2026-12-04"}
    )
    assert (modulo.catena, modulo.incluso, modulo.validita_da) == ("coop", True, "2026-12-04")


def test_modulo_si_legge_come_testata_confermata() -> None:
    modulo = ModuloTestata(catena="lidl", validita_da="2026-12-01", validita_a="2026-12-07")
    testata = modulo.leggi()
    assert isinstance(testata, TestataConfermata)
    assert testata.catena is Catena.LIDL


def _prep(stato: str, risultato: dict | None = None) -> PreparazioneLetta:
    return PreparazioneLetta(uuid.uuid4(), stato, risultato, None)


def test_messaggi_della_preparazione() -> None:
    assert messaggio_preparazione(_prep("pending")) == "Preparazione in attesa"
    assert messaggio_preparazione(_prep("done", {"esito": "da_confermare"})) is None
    assert messaggio_preparazione(_prep("done", {"esito": "scartata"})) == "Preparazione scartata."
    assert (
        messaggio_preparazione(_prep("done", {"esito": "respinta", "motivo": "più di 60 pagine"}))
        == "Volantino respinto: più di 60 pagine."
    )
