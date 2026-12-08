"""Testo incorporato di un'offerta (ADR 0031)."""

from spesometro_core.chat import da_incorporare


def test_marca_testo_e_gruppo() -> None:
    assert (
        da_incorporare("Tonno all'olio 3x80 g", marca="Mare Blu", nome_gruppo="tonno in scatola")
        == "Mare Blu | Tonno all'olio 3x80 g | tonno in scatola"
    )


def test_marca_gia_nel_testo_non_si_ripete() -> None:
    assert da_incorporare("MARE BLU tonno 80g", marca="Mare Blu") == "MARE BLU tonno 80g"


def test_senza_marca_ne_gruppo_resta_il_testo_ripulito() -> None:
    assert da_incorporare("  Biscotti \n frollini  ") == "Biscotti frollini"


def test_parti_vuote_non_compaiono() -> None:
    assert da_incorporare("Latte", marca=" ", nome_gruppo="") == "Latte"


def test_gruppo_gia_nel_testo_non_si_ripete() -> None:
    assert da_incorporare("Latte intero UHT", nome_gruppo="latte intero") == "Latte intero UHT"
