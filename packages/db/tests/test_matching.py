"""Matching senza database: dalla decisione «prodotto nuovo» ai valori di `Product`, gruppo e
alias, e la riga a peso decisa dalla normalizzazione (ticket 08).

Righe sintetiche: mai righe di scontrini reali (ADR 0011).
"""

import uuid
from dataclasses import replace
from decimal import Decimal

from spesometro_core.categorie import Categoria
from spesometro_core.enumerazioni import Attributo, Catena, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.matching_modello import (
    GruppoNuovo,
    MotivoRigaNonValida,
    ProdottoNuovo,
    RigaNonValida,
)
from spesometro_core.normalizzazione import normalizza_riga
from spesometro_db.catalogo import valori_alias, valori_gruppo, valori_prodotto
from spesometro_db.matching import prodotto_della_riga

UTENTE = uuid.uuid4()
SCONTRINO = uuid.uuid4()
GRUPPO = uuid.uuid4()
PRODOTTO = uuid.uuid4()

GRUPPO_YOGURT = GruppoNuovo(
    nome="yogurt bianco",
    categoria=Categoria.YOGURT_E_DESSERT,
    tipo_durata=TipoDurata.DURATA_STIMATA,
    durata_tipica_giorni=10,
)


def _yogurt(**modifiche: object) -> ProdottoNuovo:
    prodotto = ProdottoNuovo(
        nome="Yogurt bianco",
        marca=None,
        unita_di_vendita=UnitaDiVendita.PEZZO,
        dimensione=Decimal("0.250"),
        dimensione_stimata=False,
        unita_base=UnitaBase.KG,
        categoria=Categoria.YOGURT_E_DESSERT,
        attributi=frozenset(),
        gruppo=GRUPPO_YOGURT,
        confidenza=Decimal("0.9"),
    )
    return replace(prodotto, **modifiche)  # type: ignore[arg-type]


def test_un_prodotto_nuovo_nasce_auto_dallo_scontrino_con_la_confidenza_del_modello() -> None:
    riga = normalizza_riga("YOGURT BIANCO 2X125G", Catena.LIDL, Decimal(1))

    valori = valori_prodotto(
        _yogurt(confidenza=Decimal("0.87654")),
        dimensione_letta=riga.dimensione,
        user_id=UTENTE,
        receipt_id=SCONTRINO,
        group_id=GRUPPO,
    )

    assert valori["user_id"] == UTENTE
    assert valori["group_id"] == GRUPPO
    assert valori["fonte"] == "scontrino"
    assert valori["fonte_id"] == SCONTRINO
    assert valori["stato"] == "auto"
    # La colonna è `numeric(4,3)`.
    assert valori["confidenza"] == Decimal("0.877")
    assert valori["attributi_verificati"] is False
    assert valori["nome"] == "Yogurt bianco"
    assert valori["marca"] is None
    assert valori["unita_di_vendita"] == "pezzo"
    assert valori["unita_base"] == "kg"


def test_la_dimensione_stampata_resta_come_stampata_e_non_e_stimata() -> None:
    riga = normalizza_riga("YOGURT BIANCO 2X125G", Catena.LIDL, Decimal(1))

    valori = valori_prodotto(
        _yogurt(),
        dimensione_letta=riga.dimensione,
        user_id=UTENTE,
        receipt_id=SCONTRINO,
        group_id=GRUPPO,
    )

    assert valori["dimensione_stimata"] is False
    assert valori["dimensione_base"] == Decimal("0.250")
    # Il multipack `2 × 125 g` portato al totale, nell'unità stampata.
    assert valori["dimensione_originale_quantita"] == Decimal(250)
    assert valori["dimensione_originale_unita"] == "g"


def test_la_dimensione_proposta_dal_modello_e_stimata() -> None:
    proposta = _yogurt(dimensione=Decimal("0.5"), dimensione_stimata=True)

    valori = valori_prodotto(
        proposta, dimensione_letta=None, user_id=UTENTE, receipt_id=SCONTRINO, group_id=GRUPPO
    )

    assert valori["dimensione_stimata"] is True
    assert valori["dimensione_base"] == Decimal("0.5")
    assert valori["dimensione_originale_quantita"] == Decimal("0.5")
    assert valori["dimensione_originale_unita"] == "kg"


def test_senza_dimensione_nessun_formato() -> None:
    valori = valori_prodotto(
        _yogurt(dimensione=None),
        dimensione_letta=None,
        user_id=UTENTE,
        receipt_id=SCONTRINO,
        group_id=GRUPPO,
    )

    assert valori["dimensione_base"] is None
    assert valori["dimensione_originale_quantita"] is None
    assert valori["dimensione_originale_unita"] is None
    assert valori["dimensione_stimata"] is False


def test_gli_attributi_sono_una_lista_ordinata_e_non_verificata() -> None:
    valori = valori_prodotto(
        _yogurt(attributi=frozenset({Attributo.LATTOSIO, Attributo.GLUTINE})),
        dimensione_letta=None,
        user_id=UTENTE,
        receipt_id=SCONTRINO,
        group_id=GRUPPO,
    )

    assert valori["attributi"] == ["glutine", "lattosio"]
    assert valori["attributi_verificati"] is False


def test_il_gruppo_nuovo_eredita_la_durata_e_prende_unita_base_e_formato_dal_prodotto() -> None:
    valori = valori_gruppo(
        GRUPPO_YOGURT,
        user_id=UTENTE,
        unita_base=UnitaBase.KG,
        formato_riferimento=Decimal("0.250"),
    )

    assert valori == {
        "user_id": UTENTE,
        "nome": "yogurt bianco",
        "categoria": "yogurt e dessert",
        "unita_base": "kg",
        "formato_riferimento": Decimal("0.250"),
        "tipo_durata": "durata_stimata",
        "durata_tipica_giorni": 10,
    }
    # Il gruppo non ha provenienza propria (ADR 0014): la copre quella del `Product`.
    assert "fonte" not in valori
    assert "stato" not in valori


def test_l_alias_e_auto_con_testo_normalizzato_e_confidenza() -> None:
    valori = valori_alias(
        user_id=UTENTE,
        catena=Catena.LIDL,
        testo_grezzo="YOGURT BIANCO 2X125G",
        testo_normalizzato="yogurt bianco 2x125g",
        product_id=PRODOTTO,
        receipt_id=SCONTRINO,
        confidenza=Decimal("0.9"),
    )

    assert valori == {
        "user_id": UTENTE,
        "catena": "lidl",
        "testo_grezzo": "YOGURT BIANCO 2X125G",
        "testo_normalizzato": "yogurt bianco 2x125g",
        "product_id": PRODOTTO,
        "fonte": "scontrino",
        "fonte_id": SCONTRINO,
        "stato": "auto",
        "confidenza": Decimal("0.900"),
    }


def test_una_riga_a_peso_porta_il_prodotto_al_kg_senza_dimensione() -> None:
    # Quantità con decimali: la normalizzazione dice «a peso», qualunque cosa proponga il modello.
    riga = normalizza_riga("MELE GOLDEN SFUSE", Catena.LIDL, Decimal("1.250"))
    proposta = _yogurt(
        nome="Mele golden",
        unita_base=UnitaBase.PEZZO,
        dimensione=Decimal(6),
        dimensione_stimata=True,
        gruppo=replace(GRUPPO_YOGURT, nome="mele"),
    )

    prodotto = prodotto_della_riga(proposta, riga)

    assert isinstance(prodotto, ProdottoNuovo)
    assert prodotto.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
    assert prodotto.unita_base is UnitaBase.KG
    assert prodotto.dimensione is None
    assert prodotto.dimensione_stimata is False


def test_una_riga_a_peso_su_un_gruppo_esistente_non_al_kg_non_e_valida() -> None:
    riga = normalizza_riga("MELE GOLDEN SFUSE", Catena.LIDL, Decimal("1.250"))
    proposta = _yogurt(unita_base=UnitaBase.PEZZO, gruppo=uuid.uuid4())

    esito = prodotto_della_riga(proposta, riga)

    assert esito == RigaNonValida(MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO)


def test_una_riga_a_quantita_intera_tiene_la_proposta_del_modello() -> None:
    riga = normalizza_riga("YOGURT BIANCO 2X125G", Catena.LIDL, Decimal(1))
    proposta = _yogurt()

    assert prodotto_della_riga(proposta, riga) == proposta
