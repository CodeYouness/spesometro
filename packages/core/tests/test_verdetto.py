"""Verdetto sulle offerte (SPEC §2.3, ADR 0024): funzioni pure, casi sintetici."""

from datetime import date
from decimal import Decimal

import pytest
from spesometro_core.enumerazioni import Catena, CondizioneOfferta, StatoProvenienza, UnitaBase
from spesometro_core.verdetto import (
    Etichetta,
    Modo,
    OffertaDaGiudicare,
    OffertaNelConfronto,
    Osservazione,
    PrezzoConfrontabile,
    Verdetto,
    etichetta_per_scarto,
    offerte_per_la_home,
    piu_basse_tra_le_catene,
    prezzo_da_confrontare,
    prezzo_di_riferimento,
    riferimenti_per_gruppo,
    verdetto,
)

D = Decimal
UN_EURO = D("1.00")


def _offerta(
    *,
    prezzo_unitario: str | None = "1.00",
    unita: UnitaBase | None = UnitaBase.L,
    prezzo_confezione: str | None = "1.00",
    condizione: CondizioneOfferta = CondizioneOfferta.NESSUNA,
    stato: StatoProvenienza = StatoProvenienza.RIVISTO,
    catena: Catena = Catena.LIDL,
) -> OffertaDaGiudicare:
    return OffertaDaGiudicare(
        catena=catena,
        prezzo_unitario=None if prezzo_unitario is None else D(prezzo_unitario),
        unita=unita,
        prezzo_confezione=None if prezzo_confezione is None else D(prezzo_confezione),
        condizione=condizione,
        stato=stato,
    )


def _oss(giorno: int, prezzo: str) -> Osservazione:
    return Osservazione(date(2026, 11, giorno), D(prezzo))


# --- Prezzo di riferimento ------------------------------------------------------------------


def test_un_solo_acquisto_non_basta() -> None:
    assert prezzo_di_riferimento([_oss(1, "1.00")]) is None


def test_due_righe_dello_stesso_giorno_sono_un_acquisto_solo() -> None:
    assert prezzo_di_riferimento([_oss(1, "1.00"), _oss(1, "1.20")]) is None


def test_nessuna_osservazione() -> None:
    assert prezzo_di_riferimento([]) is None


def test_due_acquisti_danno_la_mediana() -> None:
    assert prezzo_di_riferimento([_oss(1, "1.00"), _oss(8, "1.20")]) == D("1.10")


def test_solo_i_6_acquisti_piu_recenti_entrano_nella_mediana() -> None:
    # Il vecchio prezzo del giorno 1 (5,00) è il settimo acquisto: fuori.
    osservazioni = [_oss(1, "5.00")] + [_oss(g, "1.00") for g in range(2, 8)]
    assert prezzo_di_riferimento(osservazioni) == D("1.00")


def test_le_righe_dello_stesso_giorno_entrano_tutte_nella_mediana() -> None:
    assert prezzo_di_riferimento([_oss(1, "1.00"), _oss(2, "2.00"), _oss(2, "3.00")]) == D("2.00")


def test_il_reso_non_e_un_acquisto() -> None:
    assert prezzo_di_riferimento([_oss(1, "1.00"), _oss(2, "-1.00")]) is None


def test_riferimenti_per_gruppo() -> None:
    assert riferimenti_per_gruppo({"a": [_oss(1, "1"), _oss(2, "3")], "b": [_oss(1, "1")]}) == {
        "a": D("2"),
        "b": None,
    }


# --- Prezzo da confrontare -----------------------------------------------------------------


def test_gruppo_al_litro_e_offerta_al_litro_confronta_il_prezzo_unitario() -> None:
    offerta = _offerta(prezzo_unitario="0.89", unita=UnitaBase.L, prezzo_confezione="5.34")
    assert prezzo_da_confrontare(offerta, UnitaBase.L) == PrezzoConfrontabile(
        D("0.89"), Modo.UNITARIO
    )


def test_gruppo_al_kg_e_offerta_al_litro_non_si_confronta() -> None:
    assert prezzo_da_confrontare(_offerta(unita=UnitaBase.L), UnitaBase.KG) is None


def test_gruppo_al_kg_senza_prezzo_unitario_non_si_confronta() -> None:
    offerta = _offerta(prezzo_unitario=None, unita=UnitaBase.KG)
    assert prezzo_da_confrontare(offerta, UnitaBase.KG) is None


def test_gruppo_al_pezzo_e_offerta_al_kg_confronta_a_confezione() -> None:
    offerta = _offerta(prezzo_unitario="1.98", unita=UnitaBase.KG, prezzo_confezione="0.99")
    assert prezzo_da_confrontare(offerta, UnitaBase.PEZZO) == PrezzoConfrontabile(
        D("0.99"), Modo.A_CONFEZIONE
    )


def test_gruppo_al_pezzo_e_multipack_confronta_la_confezione_intera() -> None:
    offerta = _offerta(prezzo_unitario="0.33", unita=UnitaBase.L, prezzo_confezione="2.99")
    assert prezzo_da_confrontare(offerta, UnitaBase.PEZZO) == PrezzoConfrontabile(
        D("2.99"), Modo.A_CONFEZIONE
    )


def test_gruppo_al_pezzo_e_offerta_a_pezzo_confronta_il_prezzo_a_pezzo() -> None:
    offerta = _offerta(prezzo_unitario="0.40", unita=UnitaBase.PEZZO, prezzo_confezione="2.40")
    assert prezzo_da_confrontare(offerta, UnitaBase.PEZZO) == PrezzoConfrontabile(
        D("0.40"), Modo.UNITARIO
    )


def test_gruppo_al_pezzo_senza_prezzo_di_confezione_non_si_confronta() -> None:
    offerta = _offerta(prezzo_unitario="1.98", unita=UnitaBase.KG, prezzo_confezione=None)
    assert prezzo_da_confrontare(offerta, UnitaBase.PEZZO) is None


# --- Etichette ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scarto", "etichetta"),
    [
        ("-0.81", Etichetta.ANOMALO),
        ("-0.80", Etichetta.ANOMALO),
        ("-0.79", Etichetta.CONVIENE),
        ("-0.10", Etichetta.CONVIENE),
        ("-0.09", Etichetta.NELLA_NORMA),
        ("0", Etichetta.NELLA_NORMA),
        ("0.05", Etichetta.NELLA_NORMA),
        ("0.0501", Etichetta.NON_CONVIENE),
    ],
)
def test_confini_delle_soglie(scarto: str, etichetta: Etichetta) -> None:
    assert etichetta_per_scarto(D(scarto)) is etichetta


def _verdetto(
    offerta: OffertaDaGiudicare,
    *,
    unita_base_gruppo: UnitaBase = UnitaBase.L,
    riferimento: Decimal | None = UN_EURO,
    carte_fedelta: tuple[Catena, ...] = (),
) -> Verdetto:
    return verdetto(
        offerta,
        unita_base_gruppo=unita_base_gruppo,
        riferimento=riferimento,
        carte_fedelta=carte_fedelta,
    )


def test_meno_18_per_cento_conviene_con_lo_scarto() -> None:
    v = _verdetto(_offerta(prezzo_unitario="0.82"))
    assert v.etichetta is Etichetta.CONVIENE
    assert v.scarto == D("-0.18")
    assert v.prezzo_di_riferimento == D("1.00")
    assert v.prezzo_confrontato == PrezzoConfrontabile(D("0.82"), Modo.UNITARIO)


def test_piu_caro_non_conviene() -> None:
    assert _verdetto(_offerta(prezzo_unitario="1.20")).etichetta is Etichetta.NON_CONVIENE


def test_al_pezzo_a_confezione_con_il_prezzo_pagato_a_pezzo() -> None:
    offerta = _offerta(prezzo_unitario="1.98", unita=UnitaBase.KG, prezzo_confezione="0.99")
    v = _verdetto(offerta, unita_base_gruppo=UnitaBase.PEZZO, riferimento=D("1.29"))
    assert v.etichetta is Etichetta.CONVIENE
    assert v.prezzo_confrontato is not None
    assert v.prezzo_confrontato.modo is Modo.A_CONFEZIONE


def test_senza_riferimento_storico_insufficiente() -> None:
    v = _verdetto(_offerta(), riferimento=None)
    assert (v.etichetta, v.scarto) == (Etichetta.STORICO_INSUFFICIENTE, None)


def test_unita_diverse_non_confrontabile_anche_senza_storico() -> None:
    v = _verdetto(_offerta(unita=UnitaBase.KG), riferimento=None)
    assert v.etichetta is Etichetta.NON_CONFRONTABILE


def test_meno_80_per_cento_e_anomalo() -> None:
    v = _verdetto(_offerta(prezzo_unitario="0.20"))
    assert (v.etichetta, v.scarto) == (Etichetta.ANOMALO, D("-0.80"))


def test_tre_per_due_su_gruppo_al_pezzo_solo_sconto() -> None:
    offerta = _offerta(condizione=CondizioneOfferta.MULTI_ACQUISTO, unita=UnitaBase.KG)
    v = _verdetto(offerta, unita_base_gruppo=UnitaBase.PEZZO)
    assert (v.etichetta, v.scarto) == (Etichetta.SOLO_SCONTO, None)


def test_tre_per_due_su_gruppo_al_litro_ha_il_verdetto() -> None:
    offerta = _offerta(prezzo_unitario="0.66", condizione=CondizioneOfferta.MULTI_ACQUISTO)
    assert _verdetto(offerta).etichetta is Etichetta.CONVIENE


def test_carta_non_dichiarata_serve_la_carta() -> None:
    offerta = _offerta(prezzo_unitario="0.50", condizione=CondizioneOfferta.CARTA_FEDELTA)
    assert _verdetto(offerta, carte_fedelta=(Catena.COOP,)).etichetta is Etichetta.SERVE_CARTA


def test_carta_dichiarata_vale() -> None:
    offerta = _offerta(prezzo_unitario="0.85", condizione=CondizioneOfferta.CARTA_FEDELTA)
    assert _verdetto(offerta, carte_fedelta=(Catena.LIDL,)).etichetta is Etichetta.CONVIENE


def test_abbinamento_auto_da_confermare_ma_con_verdetto() -> None:
    v = _verdetto(_offerta(prezzo_unitario="0.82", stato=StatoProvenienza.AUTO))
    assert (v.etichetta, v.abbinamento_da_confermare) == (Etichetta.CONVIENE, True)
    assert _verdetto(_offerta()).abbinamento_da_confermare is False


# --- Il più basso tra le catene -------------------------------------------------------------


def _nel_confronto(
    chiave: str,
    catena: Catena,
    prezzo: str | None,
    *,
    gruppo: str = "latte",
    unita: UnitaBase | None = UnitaBase.L,
    serve_carta: bool = False,
) -> OffertaNelConfronto:
    return OffertaNelConfronto(
        chiave=chiave,
        group_id=gruppo,
        catena=catena,
        prezzo_unitario=None if prezzo is None else D(prezzo),
        unita=unita,
        serve_carta=serve_carta,
    )


def test_il_minimo_tra_due_catene() -> None:
    offerte = [_nel_confronto("a", Catena.LIDL, "0.89"), _nel_confronto("b", Catena.COOP, "0.99")]
    assert piu_basse_tra_le_catene(offerte) == {"a"}


def test_una_sola_catena_non_e_un_confronto() -> None:
    offerte = [_nel_confronto("a", Catena.LIDL, "0.89"), _nel_confronto("b", Catena.LIDL, "0.99")]
    assert piu_basse_tra_le_catene(offerte) == set()


def test_pari_merito_entrambe() -> None:
    offerte = [_nel_confronto("a", Catena.LIDL, "0.89"), _nel_confronto("b", Catena.COOP, "0.89")]
    assert piu_basse_tra_le_catene(offerte) == {"a", "b"}


def test_unita_diverse_e_gruppi_diversi_non_si_confrontano() -> None:
    offerte = [
        _nel_confronto("a", Catena.LIDL, "0.89"),
        _nel_confronto("b", Catena.COOP, "0.10", unita=UnitaBase.KG),
        _nel_confronto("c", Catena.EUROSPIN, "0.10", gruppo="acqua"),
    ]
    assert piu_basse_tra_le_catene(offerte) == set()


def test_carta_non_dichiarata_e_prezzi_mancanti_non_partecipano() -> None:
    offerte = [
        _nel_confronto("a", Catena.LIDL, "0.89"),
        _nel_confronto("b", Catena.COOP, "0.50", serve_carta=True),
        _nel_confronto("c", Catena.EUROSPIN, None),
        _nel_confronto("d", Catena.EUROSPIN, "0.95"),
    ]
    assert piu_basse_tra_le_catene(offerte) == {"a"}


# --- Offerte che ti riguardano ---------------------------------------------------------------


Voce = tuple[str, Verdetto | None, Decimal | None]


def _voce(nome: str, etichetta: Etichetta, scarto: str | None, sconto: str | None = None) -> Voce:
    v = Verdetto(etichetta, None if scarto is None else D(scarto), None, None, False)
    return (nome, v, None if sconto is None else D(sconto))


def _ordina(
    voci: list[tuple[str, Verdetto | None, Decimal | None]], massimo: int = 10
) -> list[str]:
    return [
        nome
        for nome, _, _ in offerte_per_la_home(
            voci, verdetto_di=lambda x: x[1], sconto_di=lambda x: x[2], massimo=massimo
        )
    ]


def test_prima_le_convenienti_dal_risparmio_maggiore_poi_senza_storico_per_sconto() -> None:
    voci = [
        _voce("poco", Etichetta.CONVIENE, "-0.12"),
        _voce("senza-sconto", Etichetta.STORICO_INSUFFICIENTE, None),
        _voce("molto", Etichetta.CONVIENE, "-0.40"),
        _voce("sconto-30", Etichetta.STORICO_INSUFFICIENTE, None, "30"),
        _voce("norma", Etichetta.NELLA_NORMA, "0"),
        _voce("cara", Etichetta.NON_CONVIENE, "0.20"),
        _voce("anomala", Etichetta.ANOMALO, "-0.90"),
        ("non-mappata", None, None),  # non abbinata: nessun verdetto
    ]
    assert _ordina(voci) == ["molto", "poco", "sconto-30", "senza-sconto"]


def test_al_massimo_dieci() -> None:
    voci = [_voce(str(i), Etichetta.CONVIENE, "-0.20") for i in range(12)]
    assert _ordina(voci) == [str(i) for i in range(10)]
