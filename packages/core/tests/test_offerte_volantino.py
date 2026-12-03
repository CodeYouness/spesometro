"""Regole pure del salvataggio dei volantini: impronta e dalla pagina all'`Offer`."""

import hashlib
from datetime import date
from decimal import Decimal

from spesometro_core import CondizioneOfferta, UnitaBase
from spesometro_core.offerte_volantino import (
    impronta_immagini,
    impronta_pdf,
    offerta_da_salvare,
)
from spesometro_core.volantino import OffertaVolantino

DA, A = date(2026, 12, 1), date(2026, 12, 7)


def test_impronta_di_un_pdf_e_lo_sha256_del_file() -> None:
    assert impronta_pdf(b"%PDF-1.7 x") == hashlib.sha256(b"%PDF-1.7 x").hexdigest()


def test_impronta_delle_immagini_e_lo_sha256_degli_sha256_nell_ordine() -> None:
    a, b = b"pagina uno", b"pagina due"
    attesa = hashlib.sha256(
        (hashlib.sha256(a).hexdigest() + hashlib.sha256(b).hexdigest()).encode()
    ).hexdigest()
    assert impronta_immagini([a, b]) == attesa
    assert impronta_immagini([b, a]) != attesa


def _offerta(**campi: object) -> OffertaVolantino:
    base: dict[str, object] = {
        "testo_grezzo": "Latte intero",
        "prezzo_confezione": Decimal("1.29"),
        "condizione": CondizioneOfferta.NESSUNA,
    }
    return OffertaVolantino.model_validate(base | campi)


def test_offerta_senza_date_prende_la_validita_del_volantino() -> None:
    salvata = offerta_da_salvare(_offerta(), validita_volantino=(DA, A))
    assert (salvata.validita_da, salvata.validita_a) == (DA, A)


def test_offerta_con_date_proprie_le_tiene_e_una_sola_data_eredita_l_altra() -> None:
    propria = offerta_da_salvare(
        _offerta(validita_da=date(2026, 12, 3), validita_a=date(2026, 12, 4)),
        validita_volantino=(DA, A),
    )
    assert (propria.validita_da, propria.validita_a) == (date(2026, 12, 3), date(2026, 12, 4))
    solo_fine = offerta_da_salvare(
        _offerta(validita_a=date(2026, 12, 5)), validita_volantino=(DA, A)
    )
    assert (solo_fine.validita_da, solo_fine.validita_a) == (DA, date(2026, 12, 5))


def test_campi_dell_offerta_passano_cosi_come_sono() -> None:
    salvata = offerta_da_salvare(
        _offerta(
            marca="Milbona",
            confezione_quantita=Decimal("1"),
            confezione_unita=UnitaBase.L,
            prezzo_barrato=Decimal("1.59"),
            sconto_dichiarato=Decimal("19"),
            condizione=CondizioneOfferta.CARTA_FEDELTA,
            limite_pezzi=4,
        ),
        validita_volantino=(DA, A),
    )
    assert salvata.marca == "Milbona"
    assert (salvata.confezione_quantita, salvata.confezione_unita) == (Decimal("1"), UnitaBase.L)
    assert (salvata.prezzo_barrato, salvata.sconto_dichiarato) == (Decimal("1.59"), Decimal("19"))
    assert salvata.condizione is CondizioneOfferta.CARTA_FEDELTA
    assert (salvata.quantita_minima, salvata.limite_pezzi) == (None, 4)
