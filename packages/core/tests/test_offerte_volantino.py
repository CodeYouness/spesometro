"""Regole pure del salvataggio dei volantini: impronta e dalla pagina all'`Offer`."""

import hashlib
from datetime import date
from decimal import Decimal

from spesometro_core import CondizioneOfferta, UnitaBase
from spesometro_core.offerte_volantino import (
    StatoVolantino,
    impronta_immagini,
    impronta_pdf,
    offerta_da_salvare,
    stato_volantino,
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


def test_una_sola_data_stampata_fuori_dal_volantino_non_inverte_la_validita() -> None:
    # Fine stampata prima dell'inizio del volantino: vale solo quel giorno.
    prima = offerta_da_salvare(_offerta(validita_a=date(2026, 11, 28)), validita_volantino=(DA, A))
    assert (prima.validita_da, prima.validita_a) == (date(2026, 11, 28), date(2026, 11, 28))
    # Inizio stampato dopo la fine del volantino: idem.
    dopo = offerta_da_salvare(_offerta(validita_da=date(2026, 12, 9)), validita_volantino=(DA, A))
    assert (dopo.validita_da, dopo.validita_a) == (date(2026, 12, 9), date(2026, 12, 9))


def test_prezzo_unitario_stampato_vince_sulla_confezione() -> None:
    salvata = offerta_da_salvare(
        _offerta(
            prezzo_unitario=Decimal("2.58"),
            unita=UnitaBase.KG,
            confezione_quantita=Decimal("0.5"),
            confezione_unita=UnitaBase.KG,
        ),
        validita_volantino=(DA, A),
    )
    assert (salvata.prezzo_unitario, salvata.unita) == (Decimal("2.58"), UnitaBase.KG)


def test_prezzo_unitario_derivato_dalla_confezione_alla_scala_della_colonna() -> None:
    salvata = offerta_da_salvare(
        _offerta(
            prezzo_confezione=Decimal("1.99"),
            confezione_quantita=Decimal("0.75"),
            confezione_unita=UnitaBase.L,
        ),
        validita_volantino=(DA, A),
    )
    assert (salvata.prezzo_unitario, salvata.unita) == (Decimal("2.6533"), UnitaBase.L)


def test_prezzo_unitario_derivato_per_pezzo() -> None:
    salvata = offerta_da_salvare(
        _offerta(
            prezzo_confezione=Decimal("2.49"),
            confezione_quantita=Decimal("6"),
            confezione_unita=UnitaBase.PEZZO,
        ),
        validita_volantino=(DA, A),
    )
    assert (salvata.prezzo_unitario, salvata.unita) == (Decimal("0.4150"), UnitaBase.PEZZO)


def test_prezzo_unitario_mai_stimato_senza_confezione_completa() -> None:
    for campi in ({}, {"confezione_quantita": Decimal("1")}, {"confezione_unita": UnitaBase.KG}):
        salvata = offerta_da_salvare(_offerta(**campi), validita_volantino=(DA, A))
        assert (salvata.prezzo_unitario, salvata.unita) == (None, None)


def test_multi_acquisto_mai_calcolato_solo_stampato() -> None:
    confezione = {"confezione_quantita": Decimal("1"), "confezione_unita": UnitaBase.KG}
    multi = {"condizione": CondizioneOfferta.MULTI_ACQUISTO, "quantita_minima": 2}
    calcolato = offerta_da_salvare(_offerta(**confezione, **multi), validita_volantino=(DA, A))
    assert (calcolato.prezzo_unitario, calcolato.unita) == (None, None)
    stampato = offerta_da_salvare(
        _offerta(**confezione, **multi, prezzo_unitario=Decimal("0.99"), unita=UnitaBase.KG),
        validita_volantino=(DA, A),
    )
    assert (stampato.prezzo_unitario, stampato.unita) == (Decimal("0.99"), UnitaBase.KG)


def test_prezzo_unitario_derivato_fuori_dalla_colonna_resta_nullo() -> None:
    minuscola = {"confezione_quantita": Decimal("0.000001"), "confezione_unita": UnitaBase.KG}
    enorme = {"confezione_quantita": Decimal("100000000"), "confezione_unita": UnitaBase.PEZZO}
    for campi in (minuscola, enorme):
        salvata = offerta_da_salvare(_offerta(**campi), validita_volantino=(DA, A))
        assert salvata.prezzo_unitario is None


def test_stato_del_volantino_dai_conteggi_delle_pagine() -> None:
    def stato(incluso: bool = True, *, totale: int, fatte: int, fallite: int) -> StatoVolantino:
        return stato_volantino(incluso=incluso, totale=totale, fatte=fatte, fallite=fallite)

    assert stato(False, totale=0, fatte=0, fallite=0) is StatoVolantino.NON_INCLUSO
    assert stato(totale=3, fatte=0, fallite=0) is StatoVolantino.IN_LAVORAZIONE
    assert stato(totale=3, fatte=2, fallite=0) is StatoVolantino.IN_LAVORAZIONE
    assert stato(totale=3, fatte=1, fallite=1) is StatoVolantino.IN_LAVORAZIONE
    assert stato(totale=3, fatte=3, fallite=0) is StatoVolantino.COMPLETATO
    assert stato(totale=3, fatte=2, fallite=1) is StatoVolantino.COMPLETATO_CON_FALLITE
    assert stato(totale=3, fatte=0, fallite=3) is StatoVolantino.COMPLETATO_CON_FALLITE
