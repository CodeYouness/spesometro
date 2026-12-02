"""Coda di revisione, logica pura (in CI, senza database): ordine, effetti della conferma,
badge «non rivisto», formato in evidenza e attributi «da verificare» (ticket 13); gruppi
proponibili e gruppo nuovo (ticket 15)."""

import uuid
from decimal import Decimal
from typing import Any

from spesometro_core import TipoDurata, UnitaBase
from spesometro_core.categorie import Categoria
from spesometro_core.matching_modello import GruppoCandidato, GruppoNuovo
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    CampoNonValido,
    ProdottoInRevisione,
    gruppi_proponibili,
    leggi_gruppo_nuovo,
    ordina_per_confidenza,
    valori_cambio_gruppo,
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


def _gruppo(n: int, unita_base: UnitaBase, nome: str = "gruppo") -> GruppoCandidato:
    return GruppoCandidato(uuid.UUID(int=n), nome, Categoria.ALTRO, unita_base)


def test_si_propongono_solo_gli_altri_gruppi_con_la_stessa_unita_base_del_prodotto() -> None:
    attuale = _gruppo(200, UnitaBase.L)
    in_litri = _gruppo(201, UnitaBase.L)
    al_kg = _gruppo(202, UnitaBase.KG)
    a_pezzi = _gruppo(203, UnitaBase.PEZZO)
    prodotto = _prodotto(group_id=attuale.id, unita_base="L")

    assert gruppi_proponibili([attuale, in_litri, al_kg, a_pezzi], prodotto) == [in_litri]
    # Senza `unità_base` nessun gruppo è ammissibile.
    assert gruppi_proponibili([in_litri, al_kg], _prodotto(unita_base=None)) == []


def test_il_gruppo_nuovo_eredita_tipo_durata_e_durata_tipica_della_categoria() -> None:
    assert leggi_gruppo_nuovo("Latte fresco", "latte e panna") == GruppoNuovo(
        "Latte fresco", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 7
    )
    assert leggi_gruppo_nuovo(" Pasta ", "pasta, riso e cereali") == GruppoNuovo(
        "Pasta", Categoria.PASTA_RISO_E_CEREALI, TipoDurata.NON_DEPERIBILE, None
    )
    assert leggi_gruppo_nuovo("Pollo", "carne fresca") == GruppoNuovo(
        "Pollo", Categoria.CARNE_FRESCA, TipoDurata.SCADENZA_REALE, None
    )


def test_tipo_durata_e_durata_del_gruppo_nuovo_si_possono_cambiare() -> None:
    assert leggi_gruppo_nuovo("Latte fresco", "latte e panna", durata="5") == GruppoNuovo(
        "Latte fresco", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 5
    )
    assert leggi_gruppo_nuovo(
        "Latte UHT", "latte e panna", tipo_durata="non_deperibile", durata="5"
    ) == GruppoNuovo("Latte UHT", Categoria.LATTE_E_PANNA, TipoDurata.NON_DEPERIBILE, None)
    assert leggi_gruppo_nuovo(
        "Biscotti", "pasta, riso e cereali", tipo_durata="durata_stimata", durata="60"
    ) == GruppoNuovo("Biscotti", Categoria.PASTA_RISO_E_CEREALI, TipoDurata.DURATA_STIMATA, 60)


def test_il_gruppo_nuovo_non_valido_dice_perche() -> None:
    casi = [
        leggi_gruppo_nuovo("", "latte e panna"),
        leggi_gruppo_nuovo("Latte", ""),
        leggi_gruppo_nuovo("Latte", "latticini"),
        leggi_gruppo_nuovo("Latte", "latte e panna", tipo_durata="mensile"),
        leggi_gruppo_nuovo("Latte", "latte e panna", durata="0"),
        leggi_gruppo_nuovo("Latte", "latte e panna", durata="una settimana"),
        leggi_gruppo_nuovo("Pasta", "pasta, riso e cereali", tipo_durata="durata_stimata"),
    ]

    assert [c.messaggio if isinstance(c, CampoNonValido) else c for c in casi] == [
        "Il nome del gruppo è obbligatorio.",
        "Scegli una categoria dalla lista.",
        "Scegli una categoria dalla lista.",
        "Scegli il tipo di durata dalla lista.",
        "La durata tipica è un numero intero di giorni maggiore di zero.",
        "La durata tipica è un numero intero di giorni maggiore di zero.",
        "Indica la durata tipica in giorni.",
    ]


def test_lo_spostamento_vale_come_conferma_del_prodotto_nel_gruppo_nuovo() -> None:
    gruppo = uuid.UUID(int=7)
    assert valori_cambio_gruppo(gruppo) == {
        "stato": "rivisto",
        "dimensione_stimata": False,
        "group_id": gruppo,
    }
