import uuid

import pytest
from spesometro_core.gettoni import TipoGettone, autentico, chiave_dei_gettoni, componi, leggi

CHIAVE = chiave_dei_gettoni("segreto")
ID = uuid.UUID("11111111-2222-3333-4444-555555555555")


def _token(**cambi) -> str:
    dati = {"collegamento": ID, "generazione": 3, "sale": "s"} | cambi
    return componi(CHIAVE, TipoGettone.ACCESSO, **dati)


def test_un_token_composto_si_rilegge_ed_e_autentico() -> None:
    letto = leggi(_token(), TipoGettone.ACCESSO)
    assert letto is not None
    assert (letto.collegamento, letto.generazione) == (ID, 3)
    assert autentico(letto, CHIAVE, "s")
    assert _token() == _token()


def test_cambiare_una_parte_lo_rende_falso() -> None:
    letto = leggi(_token(), TipoGettone.ACCESSO)
    assert letto is not None
    assert not autentico(letto, CHIAVE, "altro sale")
    assert not autentico(letto, chiave_dei_gettoni("altro segreto"), "s")
    tipo, chi, _, mac = _token().split(".")
    avanti = leggi(f"{tipo}.{chi}.4.{mac}", TipoGettone.ACCESSO)
    assert avanti is not None and not autentico(avanti, CHIAVE, "s")


def test_un_token_di_accesso_non_vale_come_rinnovo() -> None:
    assert leggi(_token(), TipoGettone.RINNOVO) is None
    _, chi, generazione, mac = _token().split(".")
    finto = leggi(f"spr.{chi}.{generazione}.{mac}", TipoGettone.RINNOVO)
    assert finto is not None and not autentico(finto, CHIAVE, "s")


@pytest.mark.parametrize(
    "testo", ["", "spa", "spa.x.1.m", f"spa.{ID.hex}.-1.m", f"spa.{ID.hex}.²·.m", "a.b.c.d.e"]
)
def test_forme_sbagliate(testo: str) -> None:
    assert leggi(testo, TipoGettone.ACCESSO) is None
