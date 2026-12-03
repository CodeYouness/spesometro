"""Coda di revisione, logica pura (in CI, senza database): ordine, effetti della conferma,
badge «non rivisto», formato in evidenza e attributi «da verificare» (ticket 13); gruppi
proponibili e gruppo nuovo (ticket 15); lettura e validazione della correzione (ticket 16); il
testo di una riga messa da parte."""

import uuid
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from spesometro_core import Attributo, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.categorie import Categoria
from spesometro_core.matching_modello import GruppoCandidato, GruppoNuovo
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    CampiCorrezione,
    CampoNonValido,
    Correzione,
    ProdottoInRevisione,
    RigaMessaDaParte,
    gruppi_proponibili,
    leggi_correzione,
    leggi_gruppo_nuovo,
    ordina_per_confidenza,
    valori_cambio_gruppo,
    valori_conferma_abbinamento,
    valori_conferma_prodotto,
    valori_correzione,
)
from spesometro_web.badge import TESTO_NON_RIVISTO, non_rivisto

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.revisione import dialoghi, pagina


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
    # Il formato non si tocca: lo spostamento non lo mostra (resta stimato e da completare).
    assert valori_cambio_gruppo(gruppo) == {"stato": "rivisto", "group_id": gruppo}


def _campi(**altri: Any) -> CampiCorrezione:
    valori: dict[str, Any] = {
        "nome": "Yogurt bianco",
        "marca": "",
        "unita_di_vendita": "pezzo",
        "pezzi": "",
        "quantita": "",
        "unita": "",
        "attributi": (),
        "attributi_verificati": False,
    }
    return CampiCorrezione(**{**valori, **altri})


def test_il_formato_inserito_si_converte_in_unita_base_come_nella_normalizzazione() -> None:
    casi = {
        ("", "500", "g"): (Decimal("500"), "g", Decimal("0.5"), UnitaBase.KG),
        ("2", "125", "g"): (Decimal("250"), "g", Decimal("0.25"), UnitaBase.KG),
        ("6", "1,5", "l"): (Decimal("9"), "l", Decimal("9"), UnitaBase.L),
        ("1", "33", "cl"): (Decimal("33"), "cl", Decimal("0.33"), UnitaBase.L),
        ("", "6", "pezzo"): (Decimal("6"), "pezzo", Decimal("6"), UnitaBase.PEZZO),
        ("4", "1", "pezzo"): (Decimal("4"), "pezzo", Decimal("4"), UnitaBase.PEZZO),
    }
    for (pezzi, quantita, unita), atteso in casi.items():
        letta = leggi_correzione(_campi(pezzi=pezzi, quantita=quantita, unita=unita))
        assert isinstance(letta, Correzione), (pezzi, quantita, unita, letta)
        assert (
            letta.dimensione_originale_quantita,
            letta.dimensione_originale_unita,
            letta.dimensione_base,
            letta.unita_base,
        ) == atteso


def test_un_prodotto_a_peso_variabile_e_al_kg_senza_formato() -> None:
    letta = leggi_correzione(_campi(unita_di_vendita="peso_variabile", quantita="500", unita="g"))

    assert isinstance(letta, Correzione)
    assert (letta.unita_base, letta.dimensione_base, letta.dimensione_originale_quantita) == (
        UnitaBase.KG,
        None,
        None,
    )


def test_i_campi_vuoti_sono_mancanti_e_gli_attributi_si_leggono_in_ordine() -> None:
    letta = leggi_correzione(_campi(nome=" Yogurt ", marca="", attributi=("lattosio", "glutine")))

    assert letta == Correzione(
        nome="Yogurt",
        marca=None,
        unita_di_vendita=UnitaDiVendita.PEZZO,
        dimensione_originale_quantita=None,
        dimensione_originale_unita=None,
        dimensione_base=None,
        unita_base=None,
        attributi=(Attributo.GLUTINE, Attributo.LATTOSIO),
        attributi_verificati=False,
    )


def test_la_correzione_non_valida_dice_perche() -> None:
    casi = [
        _campi(nome=""),
        _campi(unita_di_vendita="a peso"),
        _campi(quantita="0", unita="g"),
        _campi(quantita="mezzo", unita="g"),
        _campi(quantita="1e3", unita="g"),
        _campi(quantita="500", unita=""),
        _campi(quantita="500", unita="once"),
        _campi(quantita="", unita="g"),
        _campi(pezzi="0", quantita="500", unita="g"),
        _campi(pezzi="1,5", quantita="500", unita="g"),
        _campi(attributi=("lattosio", "soia")),
    ]

    assert [
        c.messaggio if isinstance(c, CampoNonValido) else c for c in map(leggi_correzione, casi)
    ] == [
        "Il nome è obbligatorio.",
        "Scegli pezzo o peso variabile.",
        "La quantità del formato è un numero maggiore di zero.",
        "La quantità del formato è un numero maggiore di zero.",
        "La quantità del formato è un numero maggiore di zero.",
        "Scegli l'unità del formato.",
        "Scegli l'unità del formato.",
        "Indica la quantità del formato.",
        "I pezzi sono un numero intero maggiore di zero.",
        "I pezzi sono un numero intero maggiore di zero.",
        "Attributo fuori dall'insieme: soia.",
    ]


def _corretta(**altri: Any) -> Correzione:
    letta = leggi_correzione(_campi(**altri))
    assert isinstance(letta, Correzione)
    return letta


def test_la_correzione_rende_rivisto_il_prodotto_e_affidabile_il_formato() -> None:
    valori = valori_correzione(
        _corretta(marca="Bontà", quantita="500", unita="g", attributi=("lattosio",)),
        unita_base_gruppo=UnitaBase.KG,
        unita_base_attuale="kg",
    )

    assert valori == {
        "nome": "Yogurt bianco",
        "marca": "Bontà",
        "unita_di_vendita": "pezzo",
        "dimensione_originale_quantita": Decimal("500"),
        "dimensione_originale_unita": "g",
        "dimensione_base": Decimal("0.5"),
        "unita_base": "kg",
        "attributi": ["lattosio"],
        "stato": "rivisto",
        "dimensione_stimata": False,
    }


def test_attributi_verificati_solo_con_la_spunta() -> None:
    con = valori_correzione(
        _corretta(attributi_verificati=True),
        unita_base_gruppo=UnitaBase.KG,
        unita_base_attuale="kg",
    )
    senza = valori_correzione(
        _corretta(attributi=("glutine",)), unita_base_gruppo=UnitaBase.KG, unita_base_attuale="kg"
    )

    assert isinstance(con, dict) and isinstance(senza, dict)
    assert con["attributi_verificati"] is True
    # Senza spunta resta com'era: il valore non si scrive.
    assert "attributi_verificati" not in senza


def test_senza_formato_vale_l_unita_base_del_gruppo_o_quella_del_prodotto() -> None:
    nel_gruppo = valori_correzione(
        _corretta(), unita_base_gruppo=UnitaBase.PEZZO, unita_base_attuale="L"
    )
    senza_gruppo = valori_correzione(_corretta(), unita_base_gruppo=None, unita_base_attuale="L")

    assert isinstance(nel_gruppo, dict) and isinstance(senza_gruppo, dict)
    assert (nel_gruppo["unita_base"], nel_gruppo["dimensione_base"]) == ("pezzo", None)
    assert senza_gruppo["unita_base"] == "L"


def test_un_formato_in_unita_incompatibile_col_gruppo_non_si_salva() -> None:
    in_grammi = valori_correzione(
        _corretta(quantita="500", unita="g"), unita_base_gruppo=UnitaBase.L, unita_base_attuale="L"
    )
    a_peso = valori_correzione(
        _corretta(unita_di_vendita="peso_variabile"),
        unita_base_gruppo=UnitaBase.PEZZO,
        unita_base_attuale="pezzo",
    )

    assert in_grammi == CampoNonValido(
        "Il formato è in kg, ma il gruppo è in L: scegli un formato in L o cambia gruppo."
    )
    assert a_peso == CampoNonValido(
        "Un prodotto a peso variabile è al kg, ma il gruppo è in pezzo: cambia gruppo."
    )


def test_il_dialogo_di_correzione_parte_da_cio_che_ha_proposto_il_modello() -> None:
    stimato = _prodotto(
        marca="Bontà",
        dimensione_originale_quantita=Decimal("1.500"),
        dimensione_originale_unita="L",
        attributi=("lattosio",),
        attributi_verificati=True,
    )
    senza = _prodotto(dimensione_originale_quantita=None, dimensione_originale_unita=None)

    assert dialoghi.campi_iniziali(stimato) == CampiCorrezione(
        nome="Latte UHT",
        marca="Bontà",
        unita_di_vendita="pezzo",
        pezzi="",
        quantita="1,5",
        unita="l",
        attributi=("lattosio",),
        # La spunta parte sempre vuota: si mette solo per verificare.
        attributi_verificati=False,
    )
    assert (dialoghi.campi_iniziali(senza).quantita, dialoghi.campi_iniziali(senza).unita) == (
        "",
        "",
    )


def test_la_riga_messa_da_parte_si_riconosce_da_testo_catena_data_quantita_e_prezzo() -> None:
    riga = RigaMessaDaParte(
        id=uuid.UUID(int=1),
        receipt_id=uuid.UUID(int=2),
        testo_grezzo="SACCHETTI GELO",
        catena="lidl",
        data_ora=datetime(2026, 11, 24, 18, 5),
        quantita=Decimal("2.000"),
        prezzo=Decimal("0.30"),
    )
    assert pagina.testo_riga_messa_da_parte(riga) == (
        "«SACCHETTI GELO» · Lidl, 24/11/2026 18:05 · quantità 2 · 0,30 €"
    )
    a_peso = replace(riga, quantita=Decimal("1.250"), prezzo=Decimal("2"))
    assert pagina.testo_riga_messa_da_parte(a_peso).endswith("quantità 1,25 · 2,00 €")
