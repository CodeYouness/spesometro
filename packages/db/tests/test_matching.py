"""Matching senza database: dalla decisione «prodotto nuovo» ai valori di `Product`, gruppo e
alias, e la riga a peso decisa dalla normalizzazione (ticket 08).

Righe sintetiche: mai righe di scontrini reali (ADR 0011).
"""

import uuid
from dataclasses import replace
from decimal import Decimal

from spesometro_core.categorie import Categoria
from spesometro_core.decisione_matching import Candidato, DecisionePasso, Passo
from spesometro_core.enumerazioni import (
    Attributo,
    Catena,
    StatoProvenienza,
    TipoDurata,
    UnitaBase,
    UnitaDiVendita,
)
from spesometro_core.matching_modello import (
    CandidatoProdotto,
    GruppoNuovo,
    MotivoRigaNonValida,
    ProdottoNuovo,
    RigaNonValida,
    SceltaCandidato,
)
from spesometro_core.normalizzazione import normalizza_riga
from spesometro_db.catalogo import (
    AliasEsatto,
    RigaDaAbbinare,
    candidati_da_trigrammi,
    categoria_del_gruppo,
    valori_alias,
    valori_gruppo,
    valori_prodotto,
)
from spesometro_db.matching import (
    candidati_per_il_modello,
    decisione_ancora_valida,
    messi_da_parte,
    prodotto_della_riga,
)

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


# Ticket 10: dai risultati della query a trigrammi ai candidati.


def test_dai_trigrammi_un_candidato_per_prodotto_con_la_somiglianza_piu_alta() -> None:
    latte, yogurt = uuid.uuid4(), uuid.uuid4()
    # Un prodotto trovato due volte: dal suo nome e da un alias della catena.
    trovati = [(latte, 0.5), (yogurt, 0.6), (latte, 0.9)]

    candidati = candidati_da_trigrammi(trovati)

    assert candidati == (
        Candidato(latte, Decimal("0.900")),
        Candidato(yogurt, Decimal("0.600")),
    )


def test_dai_trigrammi_i_primi_dieci_in_ordine_di_somiglianza() -> None:
    prodotti = [uuid.uuid4() for _ in range(12)]
    trovati = [(p, 0.05 * (n + 1)) for n, p in enumerate(prodotti)]

    candidati = candidati_da_trigrammi(trovati)

    assert [c.product_id for c in candidati] == prodotti[::-1][:10]
    assert candidati[0].somiglianza == Decimal("0.600")


def test_la_somiglianza_di_postgres_si_arrotonda_alla_precisione_della_confidenza() -> None:
    prodotto = uuid.uuid4()
    # Il `real` di `pg_trgm` letto come `float`: 0,85 arriva appena sotto.
    (candidato,) = candidati_da_trigrammi([(prodotto, 0.8499999642372131)])

    assert candidato.somiglianza == Decimal("0.850")


def test_senza_risultati_nessun_candidato() -> None:
    assert candidati_da_trigrammi([]) == ()


# Ticket 11: i candidati per il modello, solo in zona grigia.


def _dettagli(*prodotti: uuid.UUID) -> dict[uuid.UUID, CandidatoProdotto]:
    return {
        p: CandidatoProdotto(p, f"prodotto {n}", None, None, None) for n, p in enumerate(prodotti)
    }


def test_in_zona_grigia_il_modello_riceve_i_candidati_in_ordine_di_somiglianza() -> None:
    primo, secondo = uuid.uuid4(), uuid.uuid4()
    candidati = [Candidato(primo, Decimal("0.700")), Candidato(secondo, Decimal("0.200"))]
    dettagli = _dettagli(secondo, primo)

    assert candidati_per_il_modello(candidati, dettagli) == (dettagli[primo], dettagli[secondo])


def test_sotto_la_soglia_bassa_il_modello_non_riceve_candidati() -> None:
    prodotto = uuid.uuid4()

    assert (
        candidati_per_il_modello([Candidato(prodotto, Decimal("0.399"))], _dettagli(prodotto)) == ()
    )


def test_alla_soglia_bassa_la_riga_e_in_zona_grigia() -> None:
    prodotto = uuid.uuid4()

    (candidato,) = candidati_per_il_modello(
        [Candidato(prodotto, Decimal("0.400"))], _dettagli(prodotto)
    )

    assert candidato.id == prodotto


def test_un_candidato_senza_dettagli_non_si_manda() -> None:
    mio, sconosciuto = uuid.uuid4(), uuid.uuid4()
    candidati = [Candidato(sconosciuto, Decimal("0.800")), Candidato(mio, Decimal("0.500"))]

    assert [c.id for c in candidati_per_il_modello(candidati, _dettagli(mio))] == [mio]


# Ticket 12: la categoria dei gruppi candidati.


def test_la_categoria_di_un_gruppo_viene_dalla_lista_chiusa() -> None:
    assert categoria_del_gruppo("latte e panna") is Categoria.LATTE_E_PANNA


def test_una_categoria_mancante_o_fuori_lista_lascia_il_gruppo_senza_categoria() -> None:
    assert categoria_del_gruppo(None) is None
    assert categoria_del_gruppo("gelati") is None


# Decisioni superate dalla revisione mentre il modello risponde.

ALTRO = uuid.uuid4()


def _alias(product_id: uuid.UUID, stato: StatoProvenienza = StatoProvenienza.AUTO) -> AliasEsatto:
    return AliasEsatto(product_id, GRUPPO, stato, Decimal("0.9"))


def test_l_alias_ancora_li_vale_con_lo_stato_di_adesso() -> None:
    adesso = _alias(PRODOTTO, StatoProvenienza.RIVISTO)
    assert decisione_ancora_valida(_alias(PRODOTTO), alias_ora=adesso, rifiutati=()) == adesso


def test_l_alias_sparito_o_verso_un_altro_prodotto_e_superato() -> None:
    superata = RigaNonValida(MotivoRigaNonValida.DECISIONE_SUPERATA)
    assert decisione_ancora_valida(_alias(PRODOTTO), alias_ora=None, rifiutati=()) == superata
    assert (
        decisione_ancora_valida(_alias(PRODOTTO), alias_ora=_alias(ALTRO), rifiutati=()) == superata
    )


def test_un_prodotto_rifiutato_per_il_testo_non_vale_piu() -> None:
    superata = RigaNonValida(MotivoRigaNonValida.DECISIONE_SUPERATA)
    trigrammi = DecisionePasso(Passo.TRIGRAMMI, PRODOTTO, Decimal("0.9"))
    scelta = SceltaCandidato(PRODOTTO, Decimal("0.7"))
    for decisa in (trigrammi, scelta):
        assert decisione_ancora_valida(decisa, alias_ora=None, rifiutati={PRODOTTO}) == superata
        assert decisione_ancora_valida(decisa, alias_ora=None, rifiutati={ALTRO}) == decisa


def test_un_alias_nato_intanto_verso_un_altro_prodotto_supera_la_decisione() -> None:
    superata = RigaNonValida(MotivoRigaNonValida.DECISIONE_SUPERATA)
    nuovo = _yogurt()
    assert decisione_ancora_valida(nuovo, alias_ora=_alias(ALTRO), rifiutati=()) == superata
    assert decisione_ancora_valida(nuovo, alias_ora=None, rifiutati=()) == nuovo
    non_valida = RigaNonValida(MotivoRigaNonValida.SCHEMA_VIOLATO)
    assert decisione_ancora_valida(non_valida, alias_ora=_alias(ALTRO), rifiutati=()) == non_valida


# Righe messe da parte dalla regola del «non prodotto».


def _riga(testo: str, *, forzata: bool = False) -> RigaDaAbbinare:
    return RigaDaAbbinare(uuid.uuid4(), testo, Decimal(1), prodotto_forzato=forzata)


def _da_parte(*righe: RigaDaAbbinare, con_alias: tuple[str, ...] = ()) -> frozenset[str]:
    normalizzate = {r.id: normalizza_riga(r.testo_grezzo, Catena.LIDL, r.quantita) for r in righe}
    return messi_da_parte(righe, normalizzate, con_alias=con_alias)


def test_la_regola_mette_da_parte_i_non_prodotti_e_non_i_prodotti() -> None:
    assert _da_parte(_riga("SACCHETTI GELO"), _riga("LATTE PS UHT 1L")) == {"SACCHETTI GELO"}


def test_una_riga_forzata_non_si_mette_da_parte() -> None:
    assert _da_parte(_riga("SACCHETTI GELO", forzata=True)) == frozenset()


def test_basta_una_riga_forzata_perche_tutto_il_testo_sia_prodotto() -> None:
    righe = (_riga("SACCHETTI GELO"), _riga("SACCHETTI GELO", forzata=True), _riga("SHOPPER"))
    assert _da_parte(*righe) == {"SHOPPER"}


def test_l_alias_esatto_vince_sulla_regola() -> None:
    righe = (_riga("SACCHETTI GELO"), _riga("SHOPPER"))
    assert _da_parte(*righe, con_alias=("SACCHETTI GELO",)) == {"SHOPPER"}
