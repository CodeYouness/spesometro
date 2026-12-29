"""Indice dei prezzi personale (ADR 0043): funzioni pure, casi con numeri verificabili a mano."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from spesometro_core import Catena, LivelloConfidenza
from spesometro_core.indice_prezzi import (
    AndamentoPrezzi,
    Periodo,
    ProdottoComprato,
    RigaComprata,
    StoricoCorto,
    andamento_prezzi,
)

D = Decimal
OGGI = date(2026, 12, 28)
ALLORA = OGGI - timedelta(days=150)  # primo acquisto dei casi con lo storico lungo abbastanza
ADESSO = OGGI - timedelta(days=3)
UN_ANNO_FA = ADESSO - timedelta(days=364)


def _prodotto(
    nome: str, *, gruppo: str | None = None, categoria: str | None = None, a_peso: bool = False
) -> ProdottoComprato:
    gruppo = gruppo or nome
    return ProdottoComprato(
        product_id=uuid.uuid5(uuid.NAMESPACE_OID, f"prodotto/{nome}"),
        nome=nome,
        a_peso=a_peso,
        non_rivisto=False,
        group_id=uuid.uuid5(uuid.NAMESPACE_OID, f"gruppo/{gruppo}"),
        nome_gruppo=gruppo,
        categoria=categoria,
    )


def _riga(
    prodotto: str | ProdottoComprato | None,
    giorno: date,
    prezzo: str,
    *,
    quantita: str = "1",
    sconto: str = "0",
    catena: Catena = Catena.LIDL,
) -> RigaComprata:
    return RigaComprata(
        giorno=giorno,
        catena=catena,
        quantita=D(quantita),
        prezzo=D(prezzo),
        sconto=D(sconto),
        prodotto=_prodotto(prodotto) if isinstance(prodotto, str) else prodotto,
    )


def _fermi(quanti: int, *, allora: date = ALLORA, prezzo: str = "1.00") -> list[RigaComprata]:
    """`quanti` gruppi col prezzo fermo tra i due periodi."""
    return [
        _riga(f"fermo {i}", giorno, prezzo) for i in range(quanti) for giorno in (allora, ADESSO)
    ]


def _andamento(righe: list[RigaComprata], oggi: date = OGGI) -> AndamentoPrezzi:
    risultato = andamento_prezzi(righe, oggi=oggi)
    assert isinstance(risultato, AndamentoPrezzi)
    return risultato


def _nomi(andamento: AndamentoPrezzi) -> list[str]:
    return [g.nome for g in andamento.gruppi]


# --- Indice -------------------------------------------------------------------------------


def test_le_stesse_cose_ai_prezzi_di_allora_e_di_adesso() -> None:
    righe = [
        *_fermi(4),
        _riga("latte", ALLORA, "4.00", quantita="4"),  # 1,00 € l'uno
        _riga("latte", ADESSO, "1.50"),  # adesso 1,50 €: pesa per 4, non per 1
    ]

    andamento = _andamento(righe)

    assert andamento.indice is not None
    assert andamento.indice.paniere.costo_allora == D("8.00")
    assert andamento.indice.paniere.costo_adesso == D("10.00")
    assert andamento.indice.paniere.variazione == D("0.25")
    assert andamento.copertura == 1


def test_il_prezzo_del_periodo_e_la_mediana() -> None:
    righe = [
        *_fermi(4),
        *(_riga("latte", ALLORA + timedelta(days=i), p) for i, p in enumerate(("1.00",) * 3)),
        *(_riga("latte", ADESSO, p) for p in ("1.10", "1.10", "1.90")),
    ]

    [latte] = [g for g in _andamento(righe).gruppi if g.nome == "latte"]

    assert latte.paniere.variazione == D("0.10")


def test_a_peso_variabile_conta_il_prezzo_al_chilo() -> None:
    mele = _prodotto("mele", a_peso=True)
    righe = [
        *_fermi(4),
        _riga(mele, ALLORA, "3.00", quantita="1.5"),
        _riga(mele, ADESSO, "1.10", quantita="0.5"),
    ]

    [gruppo] = [g for g in _andamento(righe).gruppi if g.nome == "mele"]

    assert gruppo.confronti[0].prezzo_allora == D("2.00")
    assert gruppo.confronti[0].prezzo_adesso == D("2.20")


def test_i_gruppi_vanno_dal_rincaro_piu_forte_in_euro_al_calo_piu_forte() -> None:
    righe = [
        *_fermi(2),
        _riga("sale", ALLORA, "0.50"),
        _riga("sale", ADESSO, "0.90"),  # +80%, ma 0,40 €
        _riga("olio", ALLORA, "8.00"),
        _riga("olio", ADESSO, "9.00"),  # +12,5%, 1,00 €
        _riga("caffè", ALLORA, "4.00"),
        _riga("caffè", ADESSO, "3.00"),
    ]

    assert _nomi(_andamento(righe)) == ["olio", "sale", "fermo 0", "fermo 1", "caffè"]


# --- Che cosa non è un cambio dei prezzi ---------------------------------------------------


def test_un_cambio_di_marca_nello_stesso_gruppo_non_si_confronta() -> None:
    righe = [
        *_fermi(5),
        _riga(_prodotto("latte di marca", gruppo="latte"), ALLORA, "1.90"),
        _riga(_prodotto("latte del discount", gruppo="latte"), ADESSO, "1.00"),
    ]

    andamento = _andamento(righe)

    assert "latte" not in _nomi(andamento)
    assert andamento.indice is not None and andamento.indice.paniere.variazione == 0
    assert andamento.copertura == D("5.00") / D("6.90")


def test_un_cambio_di_catena_non_si_confronta() -> None:
    righe = [
        *_fermi(5),
        _riga("latte", ALLORA, "1.00", catena=Catena.LIDL),
        _riga("latte", ADESSO, "1.50", catena=Catena.COOP),
    ]

    assert "latte" not in _nomi(_andamento(righe))


def test_altra_non_si_confronta_ma_conta_nella_spesa() -> None:
    righe = [
        *_fermi(5),
        _riga("latte", ALLORA, "5.00", catena=Catena.ALTRA),
        _riga("latte", ADESSO, "6.00", catena=Catena.ALTRA),
    ]

    andamento = _andamento(righe)

    assert "latte" not in _nomi(andamento)
    assert andamento.copertura == D("0.5")


def test_una_promozione_non_e_un_calo_e_la_sua_quantita_conta() -> None:
    righe = [
        *_fermi(4),
        _riga("latte", ALLORA, "1.00"),
        _riga("latte", ALLORA, "2.00", quantita="2", sconto="0.80"),
        _riga("latte", ADESSO, "1.00", sconto="0.40"),
        _riga("latte", ADESSO, "1.20"),
    ]

    [latte] = [g for g in _andamento(righe).gruppi if g.nome == "latte"]

    assert latte.paniere.variazione == D("0.20")
    assert latte.confronti[0].quantita_allora == 3


def test_solo_promozioni_in_un_periodo_niente_confronto() -> None:
    righe = [*_fermi(5), _riga("latte", ALLORA, "1.00"), _riga("latte", ADESSO, "1", sconto="0.3")]

    assert "latte" not in _nomi(_andamento(righe))


def test_un_reso_non_e_un_acquisto() -> None:
    righe = [*_fermi(5), _riga("fermo 0", ADESSO, "-1.00"), _riga("latte", ALLORA, "-3.00")]

    andamento = _andamento(righe)

    assert andamento.indice is not None and andamento.indice.paniere.variazione == 0
    assert andamento.copertura == 1


@pytest.mark.parametrize(
    ("adesso", "dubbio"), [("2.00", False), ("2.01", True), ("0.50", False), ("0.49", True)]
)
def test_oltre_il_doppio_o_sotto_la_meta_e_da_controllare(adesso: str, dubbio: bool) -> None:
    righe = [*_fermi(5), _riga("borlotti", ALLORA, "1.00"), _riga("borlotti", ADESSO, adesso)]

    andamento = _andamento(righe)

    assert [c.prodotto.nome for c in andamento.da_controllare] == (["borlotti"] if dubbio else [])
    assert ("borlotti" in _nomi(andamento)) is not dubbio
    if dubbio:
        assert andamento.copertura == D(5) / D(6)


def test_a_peso_senza_il_peso_non_si_confronta() -> None:
    """Quantità intera su un prodotto a peso: 3,60 € è il totale, non il prezzo al kg."""
    mele = _prodotto("mele", a_peso=True)
    righe = [
        *_fermi(5),
        _riga(mele, ALLORA, "3.00", quantita="1.5"),
        _riga(mele, ADESSO, "3.60", quantita="1"),
    ]

    andamento = _andamento(righe)

    assert "mele" not in _nomi(andamento)
    assert andamento.copertura == D(5) / D(8)


# --- Periodi --------------------------------------------------------------------------------


def test_senza_acquisti_niente() -> None:
    assert andamento_prezzi([], oggi=OGGI) is None
    assert andamento_prezzi([_riga("latte", OGGI + timedelta(days=1), "1")], oggi=OGGI) is None


def test_storico_corto_dice_da_quando_si_potra_confrontare() -> None:
    primo = OGGI - timedelta(days=110)
    righe = [_riga("latte", primo, "1.00"), _riga("latte", ADESSO, "1.10")]

    corto = andamento_prezzi(righe, oggi=OGGI)

    assert corto == StoricoCorto(primo, OGGI + timedelta(days=1))
    # Il giorno annunciato i due periodi si toccano senza sovrapporsi.
    pronto = _andamento(righe, OGGI + timedelta(days=1))
    assert pronto.allora.al + timedelta(days=1) == pronto.adesso.dal


def test_finche_non_c_e_un_anno_si_confronta_col_primo_periodo() -> None:
    andamento = _andamento(_fermi(5))

    assert andamento.allora == Periodo(ALLORA, ALLORA + timedelta(days=55))
    assert andamento.adesso == Periodo(OGGI - timedelta(days=55), OGGI)
    assert not andamento.a_un_anno


def test_con_un_anno_di_storico_si_confronta_la_stessa_stagione() -> None:
    andamento = _andamento(
        [
            *_fermi(5, allora=UN_ANNO_FA),
            _riga("latte", UN_ANNO_FA - timedelta(days=200), "1.00"),
        ]
    )

    assert andamento.a_un_anno
    assert andamento.allora.dal == andamento.adesso.dal - timedelta(days=364)


def test_un_anno_fa_con_pochi_dati_si_torna_al_primo_periodo() -> None:
    primo = UN_ANNO_FA - timedelta(days=200)
    andamento = _andamento([*_fermi(5, allora=primo), _riga("latte", UN_ANNO_FA, "1.00")])

    assert not andamento.a_un_anno
    assert andamento.allora.dal == primo
    assert andamento.indice is not None


# --- Soglie e confidenza ---------------------------------------------------------------------


def test_sotto_cinque_gruppi_niente_percentuale_ma_i_confronti_restano() -> None:
    andamento = _andamento(_fermi(4))

    assert andamento.indice is None
    assert len(andamento.gruppi) == 4


def test_sotto_il_30_per_cento_della_spesa_niente_percentuale() -> None:
    # Una riga da abbinare conta nella spesa: 5 € confrontati su 20.
    andamento = _andamento([*_fermi(5), _riga(None, ALLORA, "15.00")])

    assert andamento.copertura == D("0.25")
    assert andamento.indice is None


@pytest.mark.parametrize(
    ("gruppi", "non_abbinata", "attesa"),
    [
        (15, "10.00", LivelloConfidenza.ALTA),  # 60%
        (15, "10.01", LivelloConfidenza.MEDIA),
        (14, "0.01", LivelloConfidenza.MEDIA),
        (10, "15.00", LivelloConfidenza.MEDIA),  # 40%
        (10, "15.01", LivelloConfidenza.BASSA),
        (9, "0.01", LivelloConfidenza.BASSA),
    ],
)
def test_confidenza(gruppi: int, non_abbinata: str, attesa: LivelloConfidenza) -> None:
    andamento = _andamento([*_fermi(gruppi), _riga(None, ALLORA, non_abbinata)])

    assert andamento.indice is not None and andamento.indice.livello_confidenza is attesa


def test_confidenza_bassa_se_un_gruppo_decide_da_solo() -> None:
    righe = [*_fermi(15), _riga("prosciutto", ALLORA, "16"), _riga("prosciutto", ADESSO, "17")]

    indice = _andamento(righe).indice

    assert indice is not None and indice.livello_confidenza is LivelloConfidenza.BASSA


def test_confidenza_bassa_con_molto_da_controllare() -> None:
    righe = [*_fermi(15), _riga("borlotti", ALLORA, "2.00"), _riga("borlotti", ADESSO, "0.40")]

    indice = _andamento(righe).indice

    assert indice is not None and indice.livello_confidenza is LivelloConfidenza.BASSA


# --- Stagione ---------------------------------------------------------------------------------


def _con_le_arance(allora: date) -> list[RigaComprata]:
    arance = _prodotto("arance", categoria="frutta")
    return [
        *_fermi(5, allora=allora),
        _riga(arance, allora, "1.00"),
        _riga(arance, ADESSO, "1.60"),
    ]


def test_senza_un_anno_l_indice_anche_senza_frutta_e_verdura() -> None:
    andamento = _andamento(_con_le_arance(ALLORA))

    assert andamento.indice is not None and andamento.indice.paniere.variazione == D("0.1")
    assert andamento.indice_senza_stagione is not None
    assert andamento.indice_senza_stagione.paniere.variazione == 0


def test_senza_frutta_e_verdura_la_confidenza_e_quella_dei_gruppi_rimasti() -> None:
    frutta = [_prodotto(f"frutto {i}", categoria="frutta") for i in range(10)]
    righe = [*_fermi(5), *(_riga(f, giorno, "0.50") for f in frutta for giorno in (ALLORA, ADESSO))]

    andamento = _andamento(righe)

    assert andamento.indice is not None and andamento.indice_senza_stagione is not None
    assert andamento.indice.livello_confidenza is LivelloConfidenza.ALTA
    assert andamento.indice_senza_stagione.livello_confidenza is LivelloConfidenza.BASSA


def test_a_un_anno_o_senza_frutta_una_cifra_sola() -> None:
    assert _andamento(_con_le_arance(UN_ANNO_FA)).indice_senza_stagione is None
    assert _andamento(_fermi(5)).indice_senza_stagione is None
