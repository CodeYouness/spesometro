"""Frase d'apertura e riga del giorno della home (DESIGN.md, «Home»)."""

import uuid
from datetime import date
from decimal import Decimal

from spesometro_core.verdetto import Etichetta, Verdetto
from spesometro_db.verdetti import OffertaConVerdetto
from spesometro_db.volantini import OffertaLetta
from spesometro_web.volantini.home_testi import (
    TESTO_NESSUNA_OFFERTA,
    frase_apertura,
    riga_del_giorno,
)


def _offerta(gruppo: str, etichetta: Etichetta, scarto: str | None) -> OffertaConVerdetto:
    offerta = OffertaLetta(
        id=uuid.uuid4(),
        catena="lidl",
        testo_grezzo="Spaghetti 500 g",
        marca=None,
        prezzo_confezione=Decimal("0.59"),
        prezzo_unitario=Decimal("1.18"),
        unita="kg",
        condizione="nessuna",
        quantita_minima=None,
        limite_pezzi=None,
        validita_da=None,
        validita_a=None,
        group_id=uuid.uuid4(),
        nome_gruppo=gruppo,
        confidenza=Decimal("0.9"),
    )
    verdetto = Verdetto(
        etichetta=etichetta,
        scarto=Decimal(scarto) if scarto else None,
        prezzo_confrontato=None,
        prezzo_di_riferimento=None,
        abbinamento_da_confermare=False,
    )
    return OffertaConVerdetto(offerta=offerta, verdetto=verdetto, piu_bassa_tra_le_catene=False)


def test_frase_con_la_migliore() -> None:
    offerte = [
        _offerta("Pasta di semola", Etichetta.CONVIENE, "-0.33"),
        _offerta("Biscotti", Etichetta.CONVIENE, "-0.20"),
        _offerta("Cioccolato", Etichetta.STORICO_INSUFFICIENTE, None),
    ]
    assert (
        frase_apertura(offerte)
        == "3 offerte su ciò che compri questa settimana. La migliore: pasta di semola, −33%."
    )


def test_frase_senza_conviene() -> None:
    offerte = [_offerta("Cioccolato", Etichetta.STORICO_INSUFFICIENTE, None)]
    assert frase_apertura(offerte) == "1 offerta su ciò che compri questa settimana."


def test_le_sigle_restano_maiuscole() -> None:
    offerte = [_offerta("UHT intero", Etichetta.CONVIENE, "-0.1")]
    assert frase_apertura(offerte).endswith("La migliore: UHT intero, −10%.")


def test_frase_senza_offerte() -> None:
    assert frase_apertura([]) == TESTO_NESSUNA_OFFERTA


def test_riga_del_giorno() -> None:
    assert riga_del_giorno(date(2026, 12, 8)) == "Martedì 8 dicembre · settimana 50"


def test_riga_del_giorno_con_le_catene_delle_offerte() -> None:
    riga = riga_del_giorno(date(2026, 12, 8), ["lidl", "coop", "lidl"])
    assert riga == "Martedì 8 dicembre · settimana 50 · Coop, Lidl"
    assert TESTO_NESSUNA_OFFERTA == "Nessuna offerta su ciò che compri questa settimana."
