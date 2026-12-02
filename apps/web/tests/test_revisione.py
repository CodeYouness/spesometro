"""Coda di revisione, logica pura (in CI, senza database): ordine, effetti della conferma,
badge «non rivisto», formato in evidenza e attributi «da verificare» (ticket 13)."""

import uuid
from decimal import Decimal
from typing import Any

from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    ProdottoInRevisione,
    ordina_per_confidenza,
    valori_conferma_abbinamento,
    valori_conferma_prodotto,
)
from spesometro_web.badge import TESTO_NON_RIVISTO, non_rivisto

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.revisione import pagina


def _abbinamento(confidenza: str | None, n: int = 1) -> AbbinamentoInRevisione:
    return AbbinamentoInRevisione(
        id=uuid.UUID(int=n),
        confidenza=None if confidenza is None else Decimal(confidenza),
        testo_grezzo="LATTE UHT 1L",
        catena="lidl",
        product_id=uuid.UUID(int=100),
        nome_prodotto="Latte UHT",
    )


def _prodotto(confidenza: str | None = "0.9", n: int = 2, **altri: Any) -> ProdottoInRevisione:
    valori: dict[str, Any] = {
        "id": uuid.UUID(int=n),
        "confidenza": None if confidenza is None else Decimal(confidenza),
        "stato": "auto",
        "nome": "Latte UHT",
        "marca": None,
        "group_id": uuid.UUID(int=200),
        "nome_gruppo": "latte",
        "unita_di_vendita": "pezzo",
        "dimensione_originale_quantita": Decimal("1"),
        "dimensione_originale_unita": "L",
        "dimensione_base": Decimal("1"),
        "unita_base": "L",
        "attributi": (),
        "attributi_verificati": False,
        "dimensione_stimata": False,
    }
    return ProdottoInRevisione(**{**valori, **altri})


def test_prima_i_casi_meno_sicuri_e_senza_confidenza_in_testa() -> None:
    alta, bassa = _prodotto("0.95", n=1), _abbinamento("0.30", n=2)
    senza = _prodotto(None, n=3)
    pari_prodotto, pari_abbinamento = _prodotto("0.60", n=4), _abbinamento("0.60", n=5)

    ordinati = ordina_per_confidenza([alta, pari_prodotto, bassa, senza, pari_abbinamento])

    assert ordinati == [senza, bassa, pari_abbinamento, pari_prodotto, alta]


def test_la_conferma_di_un_prodotto_toglie_la_stima_del_formato_e_non_tocca_gli_attributi() -> None:
    assert valori_conferma_prodotto() == {"stato": "rivisto", "dimensione_stimata": False}


def test_la_conferma_di_un_abbinamento_cambia_solo_lo_stato() -> None:
    assert valori_conferma_abbinamento() == {"stato": "rivisto"}


def test_il_badge_non_rivisto_compare_solo_sui_dati_auto() -> None:
    assert TESTO_NON_RIVISTO == "non rivisto"
    assert [non_rivisto(s) for s in ("auto", "rivisto", "rifiutato")] == [True, False, False]


def test_il_formato_stimato_dal_modello_e_in_evidenza() -> None:
    letto = _prodotto(dimensione_originale_quantita=Decimal("500"), dimensione_originale_unita="g")
    stimato = _prodotto(
        dimensione_originale_quantita=Decimal("1.500"),
        dimensione_originale_unita="L",
        dimensione_base=Decimal("1.500"),
        dimensione_stimata=True,
    )
    a_peso = _prodotto(
        unita_di_vendita="peso_variabile",
        unita_base="kg",
        dimensione_originale_quantita=None,
        dimensione_originale_unita=None,
        dimensione_base=None,
    )
    senza = _prodotto(
        dimensione_originale_quantita=None, dimensione_originale_unita=None, dimensione_base=None
    )

    assert [pagina.testo_formato(p) for p in (letto, stimato, a_peso, senza)] == [
        "Formato: 500 g",
        "Formato stimato: 1,5 L",
        "A peso (kg)",
        "Formato: mancante",
    ]
    assert [pagina.formato_in_evidenza(p) for p in (letto, stimato, a_peso, senza)] == [
        False,
        True,
        False,
        False,
    ]


def test_gli_attributi_non_verificati_sono_da_verificare_anche_se_vuoti() -> None:
    con = _prodotto(attributi=("glutine", "lattosio"))
    vuoti = _prodotto(attributi=())
    verificati = _prodotto(attributi=("lattosio",), attributi_verificati=True)

    assert [pagina.testo_attributi(p) for p in (con, vuoti, verificati)] == [
        "Attributi: glutine, lattosio",
        "Attributi: nessuno",
        "Attributi: lattosio",
    ]
    assert [pagina.da_verificare(p) for p in (con, vuoti, verificati)] == [True, True, False]
