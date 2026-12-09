"""Lista ottimizzata (SPEC §2.3, ADR 0026): funzioni pure, casi sintetici."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from spesometro_core.enumerazioni import (
    Attributo,
    Catena,
    CondizioneOfferta,
    LivelloConfidenza,
    StatoProvenienza,
    TipoDurata,
    TipoEsclusione,
    UnitaBase,
)
from spesometro_core.lista import (
    CatenaAbituale,
    Esclusione,
    FontePrezzo,
    GruppoPerLista,
    MotivoScarto,
    OffertaPerLista,
    aggiungi_scorta_extra,
    catena_abituale,
    lista_come_testo,
    misura_del_gruppo,
    ottimizza,
    prezzi_in_catena,
)
from spesometro_core.verdetto import Misura, OffertaDaGiudicare

D = Decimal
OGGI = date(2026, 12, 5)
LIDL, EUROSPIN, COOP, ALTRA = Catena.LIDL, Catena.EUROSPIN, Catena.COOP, Catena.ALTRA


def _offerta(
    catena: Catena,
    prezzo: str,
    *,
    unita: UnitaBase = UnitaBase.L,
    confezione: str | None = None,
    condizione: CondizioneOfferta = CondizioneOfferta.NESSUNA,
    chiave: str = "o",
    verificati: bool = True,
    attributi: frozenset[Attributo] = frozenset(),
    quantita_minima: int | None = None,
    confezione_in_unita_base: str | None = None,
    limite_pezzi: int | None = None,
) -> OffertaPerLista:
    return OffertaPerLista(
        chiave=chiave,
        offerta=OffertaDaGiudicare(
            catena=catena,
            prezzo_unitario=D(prezzo),
            unita=unita,
            prezzo_confezione=None if confezione is None else D(confezione),
            condizione=condizione,
            stato=StatoProvenienza.RIVISTO,
        ),
        quantita_minima=quantita_minima,
        confezione_in_unita_base=None
        if confezione_in_unita_base is None
        else D(confezione_in_unita_base),
        attributi=attributi,
        attributi_verificati=verificati,
        limite_pezzi=limite_pezzi,
    )


def _gruppo(
    gid: str = "latte",
    *,
    quantita: str = "2",
    unita: UnitaBase = UnitaBase.L,
    offerte: dict[Catena, list[OffertaPerLista]] | None = None,
    pagati: dict[Catena, dict[Misura, Decimal]] | None = None,
    riferimento: str | None = "1.00",
    **altro: object,
) -> GruppoPerLista:
    misura = Misura(unita.value)
    return GruppoPerLista(
        group_id=gid,
        nome=gid,
        unita_base=unita,
        quantita=D(quantita),
        offerte=offerte or {},
        ultimi_pagati=pagati if pagati is not None else {COOP: {misura: D("1.00")}},
        riferimenti={misura: None if riferimento is None else D(riferimento)},
        **altro,  # type: ignore[arg-type]
    )


ABITUALE_COOP = CatenaAbituale(COOP, dedotta=True)


# --- Catena abituale ----------------------------------------------------------------------


def test_catena_abituale_scelta_vince():
    assert catena_abituale(LIDL, [(OGGI, COOP)], oggi=OGGI) == CatenaAbituale(LIDL, False)


def test_catena_abituale_dedotta_dai_giorni_negli_ultimi_90():
    giorni = [
        (date(2026, 11, 1), COOP),
        (date(2026, 11, 8), COOP),
        (date(2026, 11, 8), COOP),  # stesso giorno: conta una volta
        (date(2026, 11, 20), LIDL),
        (date(2026, 7, 1), LIDL),  # fuori dai 90 giorni
        (date(2026, 7, 2), LIDL),
    ]
    assert catena_abituale(None, giorni, oggi=OGGI) == CatenaAbituale(COOP, True)


def test_catena_abituale_a_parita_la_piu_recente():
    giorni = [(date(2026, 11, 1), COOP), (date(2026, 11, 20), LIDL)]
    assert catena_abituale(None, giorni, oggi=OGGI).catena is LIDL


def test_catena_abituale_senza_spesa_recente_ultimo_scontrino():
    giorni = [(date(2026, 1, 1), COOP), (date(2026, 2, 1), EUROSPIN)]
    assert catena_abituale(None, giorni, oggi=OGGI).catena is EUROSPIN


def test_catena_abituale_senza_scontrini():
    assert catena_abituale(None, [], oggi=OGGI) is None


# --- Prezzo in catena ---------------------------------------------------------------------


def test_prezzo_in_catena_ordine_delle_fonti():
    g = _gruppo(
        offerte={LIDL: [_offerta(LIDL, "0.80")]},
        pagati={EUROSPIN: {Misura.L: D("0.95")}, COOP: {Misura.L: D("1.10")}},
    )
    p = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=[])
    assert p.misura is Misura.L
    assert p.per_catena[LIDL].fonte is FontePrezzo.OFFERTA
    assert p.per_catena[EUROSPIN].fonte is FontePrezzo.ULTIMO_PAGATO
    assert p.per_catena[COOP].prezzo == D("1.10")


def test_riferimento_solo_nella_catena_abituale():
    g = _gruppo(pagati={})
    p = prezzi_in_catena(g, abituale=LIDL, carte_fedelta=[], esclusioni=[])
    assert set(p.per_catena) == {LIDL}
    assert p.per_catena[LIDL].fonte is FontePrezzo.RIFERIMENTO


def test_offerta_in_altra_misura_non_si_usa():
    g = _gruppo(offerte={LIDL: [_offerta(LIDL, "0.80", unita=UnitaBase.KG)]})
    p = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=[])
    assert LIDL not in p.per_catena
    assert MotivoScarto.NON_CONFRONTABILE in p.scarti


def test_offerta_con_carta_non_dichiarata():
    o = _offerta(LIDL, "0.80", condizione=CondizioneOfferta.CARTA_FEDELTA)
    g = _gruppo(offerte={LIDL: [o]})
    senza = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=[])
    con = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[LIDL], esclusioni=[])
    assert LIDL not in senza.per_catena and MotivoScarto.SERVE_CARTA in senza.scarti
    assert con.per_catena[LIDL].prezzo == D("0.80")


def test_multi_acquisto_solo_con_quantita_minima():
    o = _offerta(
        LIDL,
        "0.80",
        condizione=CondizioneOfferta.MULTI_ACQUISTO,
        quantita_minima=3,
        confezione_in_unita_base="1",
    )
    poco = prezzi_in_catena(
        _gruppo(quantita="2", offerte={LIDL: [o]}), abituale=COOP, carte_fedelta=[], esclusioni=[]
    )
    basta = prezzi_in_catena(
        _gruppo(quantita="3", offerte={LIDL: [o]}), abituale=COOP, carte_fedelta=[], esclusioni=[]
    )
    assert LIDL not in poco.per_catena
    assert basta.per_catena[LIDL].prezzo == D("0.80")


def test_multi_acquisto_mai_sui_gruppi_al_pezzo():
    o = _offerta(
        LIDL,
        "0.80",
        unita=UnitaBase.PEZZO,
        condizione=CondizioneOfferta.MULTI_ACQUISTO,
        quantita_minima=1,
        confezione_in_unita_base="1",
    )
    g = _gruppo(unita=UnitaBase.PEZZO, quantita="5", offerte={LIDL: [o]})
    p = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=[])
    assert LIDL not in p.per_catena


def test_prezzo_anomalo_non_entra():
    g = _gruppo(offerte={LIDL: [_offerta(LIDL, "0.20")]})
    p = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=[])
    assert LIDL not in p.per_catena and MotivoScarto.ANOMALO in p.scarti


def test_esclusioni_allergia_fail_closed_e_dieta():
    non_verificata = _offerta(LIDL, "0.80", verificati=False)
    con_glutine = _offerta(EUROSPIN, "0.70", attributi=frozenset({Attributo.GLUTINE}))
    g = _gruppo(offerte={LIDL: [non_verificata], EUROSPIN: [con_glutine]})
    allergia = [Esclusione(Attributo.GLUTINE, TipoEsclusione.ALLERGIA)]
    dieta = [Esclusione(Attributo.MAIALE, TipoEsclusione.DIETA)]
    pa = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=allergia)
    assert LIDL not in pa.per_catena and EUROSPIN not in pa.per_catena
    assert {MotivoScarto.DA_VERIFICARE, MotivoScarto.ESCLUSO} <= pa.scarti
    pd = prezzi_in_catena(g, abituale=COOP, carte_fedelta=[], esclusioni=dieta)
    assert {LIDL, EUROSPIN} <= set(pd.per_catena)


def test_misura_del_gruppo_senza_storico_dalle_offerte():
    o = _offerta(LIDL, "0.30", unita=UnitaBase.KG, confezione="1.20")
    g = _gruppo(unita=UnitaBase.PEZZO, pagati={}, riferimento=None, offerte={LIDL: [o]})
    assert misura_del_gruppo(g, COOP) is Misura.CONFEZIONE


def _campi(g: GruppoPerLista, **cambi: object) -> dict[str, object]:
    campi = {f: getattr(g, f) for f in GruppoPerLista.__slots__}  # type: ignore[attr-defined]
    campi.update(cambi)
    return campi


# --- Soglia di viaggio --------------------------------------------------------------------


def _latte_e_pasta(prezzo_lidl_latte: str, prezzo_lidl_pasta: str) -> list[GruppoPerLista]:
    return [
        _gruppo(
            "latte",
            quantita="10",
            offerte={LIDL: [_offerta(LIDL, prezzo_lidl_latte)]},
            pagati={COOP: {Misura.L: D("1.00")}},
        ),
        _gruppo(
            "pasta",
            quantita="4",
            unita=UnitaBase.KG,
            offerte={LIDL: [_offerta(LIDL, prezzo_lidl_pasta, unita=UnitaBase.KG)]},
            pagati={COOP: {Misura.KG: D("2.00")}},
            riferimento="2.00",
        ),
    ]


def test_sotto_soglia_tutto_nella_catena_abituale():
    # Risparmio Lidl: 10 × 0,05 + 4 × 0,20 = 1,30 € < 5 €.
    p = ottimizza(
        _latte_e_pasta("0.95", "1.80"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("5"),
        max_negozi=2,
    )
    assert p.catene == (COOP,)
    assert {r.catena for r in p.righe} == {COOP}
    assert p.totale == D("18.00")
    assert p.scartata == (LIDL, D("1.30"))
    assert any("sotto la soglia" in s for s in p.spiegazione)


def test_sopra_soglia_la_catena_entra_con_i_gruppi_che_conviene_spostare():
    # Latte da Lidl: 10 × 0,40 = 4,00 € di risparmio; pasta più cara da Lidl: resta in Coop.
    # Sommati: 4,00 €; con soglia 3 € Lidl entra.
    p = ottimizza(
        _latte_e_pasta("0.60", "2.50"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("3"),
        max_negozi=2,
    )
    assert p.catene == (COOP, LIDL)
    catene = {r.group_id: r.catena for r in p.righe}
    assert catene == {"latte": LIDL, "pasta": COOP}
    assert p.risparmi == {LIDL: D("4.00")}
    assert p.risparmio == D("4.00")
    assert p.totale == D("14.00")


def test_somma_dei_gruppi_spostati_supera_la_soglia():
    # Da solo nessun gruppo fa 5 €, insieme sì: 10 × 0,30 + 4 × 0,60 = 5,40 €.
    p = ottimizza(
        _latte_e_pasta("0.70", "1.40"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("5"),
        max_negozi=2,
    )
    assert p.catene == (COOP, LIDL)
    assert p.risparmi[LIDL] == D("5.40")


def test_max_negozi_uno_resta_nell_abituale():
    p = ottimizza(
        _latte_e_pasta("0.10", "0.50"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("1"),
        max_negozi=1,
    )
    assert p.catene == (COOP,)


def test_max_negozi_tre_e_scelta_del_costo_minimo():
    gruppi = [
        _gruppo("latte", quantita="10", offerte={LIDL: [_offerta(LIDL, "0.50")]}),
        _gruppo(
            "pasta",
            quantita="10",
            unita=UnitaBase.KG,
            offerte={EUROSPIN: [_offerta(EUROSPIN, "1.00", unita=UnitaBase.KG)]},
            pagati={COOP: {Misura.KG: D("2.00")}},
            riferimento="2.00",
        ),
    ]
    due = ottimizza(gruppi, abituale=ABITUALE_COOP, risparmio_minimo=D("5"), max_negozi=2)
    tre = ottimizza(gruppi, abituale=ABITUALE_COOP, risparmio_minimo=D("5"), max_negozi=3)
    assert due.catene == (COOP, EUROSPIN)  # 10 € di risparmio contro 5 €
    assert tre.catene == (COOP, LIDL, EUROSPIN)
    assert tre.risparmio == D("15.00")


def test_pari_costo_resta_nell_abituale():
    gruppi = [_gruppo(offerte={LIDL: [_offerta(LIDL, "1.00")]})]
    p = ottimizza(gruppi, abituale=ABITUALE_COOP, risparmio_minimo=D("0"), max_negozi=2)
    assert p.catene == (COOP,)
    assert p.righe[0].catena is COOP


def test_gruppo_senza_prezzo_resta_nell_abituale_fuori_dal_totale():
    gruppi = [
        _gruppo("latte", quantita="1"),
        _gruppo("sale", quantita="1", pagati={}, riferimento=None),
    ]
    p = ottimizza(gruppi, abituale=ABITUALE_COOP, risparmio_minimo=D("5"), max_negozi=2)
    sale = next(r for r in p.righe if r.group_id == "sale")
    assert sale.catena is COOP and sale.prezzo is None and sale.costo is None
    assert p.totale == D("1.00")
    assert any("senza prezzo" in s for s in p.spiegazione)
    assert (
        "1 voce senza prezzo: resta nella catena abituale e non entra nel totale." in p.spiegazione
    )


def test_gruppo_senza_prezzo_nell_abituale_va_dove_costa_ma_non_conta():
    gruppi = [
        _gruppo("latte", quantita="10", offerte={LIDL: [_offerta(LIDL, "0.40")]}),
        _gruppo("uova", quantita="1", pagati={LIDL: {Misura.L: D("2.00")}}, riferimento=None),
    ]
    p = ottimizza(gruppi, abituale=ABITUALE_COOP, risparmio_minimo=D("5"), max_negozi=2)
    assert p.catene == (COOP, LIDL)
    assert p.risparmi[LIDL] == D("6.00")
    uova = next(r for r in p.righe if r.group_id == "uova")
    assert uova.catena is LIDL


def test_righe_in_ordine_di_catena_e_nome():
    p = ottimizza(
        _latte_e_pasta("0.60", "1.00"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("1"),
        max_negozi=2,
    )
    assert [r.group_id for r in p.righe] == ["latte", "pasta"]
    assert all(r.catena is LIDL for r in p.righe)


# --- Scorta extra -------------------------------------------------------------------------


def _pasta_in_offerta(**altro: object) -> GruppoPerLista:
    campi: dict[str, object] = dict(
        quantita="0",
        unita=UnitaBase.KG,
        offerte={COOP: [_offerta(COOP, "1.50", unita=UnitaBase.KG)]},
        pagati={COOP: {Misura.KG: D("2.00")}},
        riferimento="2.00",
        tipo_durata=TipoDurata.NON_DEPERIBILE,
        tasso_consumo=D("0.1"),
        livello_confidenza=LivelloConfidenza.MEDIA,
    )
    campi.update(altro)
    return _gruppo("pasta", **campi)  # type: ignore[arg-type]


def _base(gruppi: list[GruppoPerLista]):
    return ottimizza(gruppi, abituale=ABITUALE_COOP, risparmio_minimo=D("5"), max_negozi=2)


def test_scorta_extra_non_deperibile_riga_nuova():
    g = _pasta_in_offerta()
    p = aggiungi_scorta_extra(_base([g]), [g], risparmio_minimo=D("5"))
    (riga,) = p.righe
    assert riga.scorta_extra == D("1.4") and riga.quantita == D("1.4")
    assert riga.costo == D("2.10")
    assert p.risparmio_scorta == D("0.70")
    assert any("scorta extra" in s for s in p.spiegazione)


def test_scorta_extra_sotto_il_20_per_cento_niente():
    g = _pasta_in_offerta(offerte={COOP: [_offerta(COOP, "1.70", unita=UnitaBase.KG)]})
    p = aggiungi_scorta_extra(_base([g]), [g])
    assert p.righe == ()


def test_scorta_extra_si_somma_alla_riga_in_lista():
    g = _pasta_in_offerta(quantita="1")
    p = aggiungi_scorta_extra(_base([g]), [g])
    (riga,) = p.righe
    assert riga.quantita == D("2.4") and riga.scorta_extra == D("1.4")
    assert riga.prezzo.fonte is FontePrezzo.OFFERTA


def test_scorta_extra_solo_nelle_catene_della_lista():
    g = _pasta_in_offerta(offerte={LIDL: [_offerta(LIDL, "1.00", unita=UnitaBase.KG)]})
    p = aggiungi_scorta_extra(_base([g]), [g])
    assert p.righe == ()


def test_scorta_extra_regole_per_tipo_durata():
    scadenza = _pasta_in_offerta(tipo_durata=TipoDurata.SCADENZA_REALE)
    assert aggiungi_scorta_extra(_base([scadenza]), [scadenza]).righe == ()
    senza_tasso = _pasta_in_offerta(tasso_consumo=None)
    assert aggiungi_scorta_extra(_base([senza_tasso]), [senza_tasso]).righe == ()
    bassa = _pasta_in_offerta(
        tipo_durata=TipoDurata.DURATA_STIMATA,
        livello_confidenza=LivelloConfidenza.BASSA,
        durata_tipica_giorni=365,
    )
    assert aggiungi_scorta_extra(_base([bassa]), [bassa]).righe == ()
    # 1,4 kg a 0,1 al giorno = 14 giorni; margine 50% → servono 21 giorni di durata.
    corta = _pasta_in_offerta(tipo_durata=TipoDurata.DURATA_STIMATA, durata_tipica_giorni=20)
    assert aggiungi_scorta_extra(_base([corta]), [corta]).righe == ()
    lunga = _pasta_in_offerta(tipo_durata=TipoDurata.DURATA_STIMATA, durata_tipica_giorni=21)
    assert len(aggiungi_scorta_extra(_base([lunga]), [lunga]).righe) == 1


def test_scorta_extra_alla_confidenza_alta_come_alla_media():
    # Livello 2 (ADR 0029): la regola vuole confidenza ≥ media, quindi anche `alta`.
    alta = _pasta_in_offerta(
        tipo_durata=TipoDurata.DURATA_STIMATA,
        livello_confidenza=LivelloConfidenza.ALTA,
        durata_tipica_giorni=21,
    )
    assert len(aggiungi_scorta_extra(_base([alta]), [alta]).righe) == 1


def test_scorta_extra_scadenza_reale_solo_se_la_scadenza_copre_il_consumo():
    # 1,4 kg a 0,1 al giorno = 14 giorni: la scadenza inserita deve coprirli, senza margine.
    corta = _pasta_in_offerta(tipo_durata=TipoDurata.SCADENZA_REALE, giorni_alla_scadenza=13)
    assert aggiungi_scorta_extra(_base([corta]), [corta]).righe == ()
    giusta = _pasta_in_offerta(tipo_durata=TipoDurata.SCADENZA_REALE, giorni_alla_scadenza=14)
    assert len(aggiungi_scorta_extra(_base([giusta]), [giusta]).righe) == 1


def test_scorta_extra_limite_pezzi():
    o = _offerta(COOP, "1.00", unita=UnitaBase.PEZZO, limite_pezzi=3)
    g = _gruppo(
        "uova",
        quantita="2",
        unita=UnitaBase.PEZZO,
        offerte={COOP: [o]},
        pagati={COOP: {Misura.PEZZO: D("2.00")}},
        riferimento="2.00",
        tipo_durata=TipoDurata.NON_DEPERIBILE,
        tasso_consumo=D("1"),
        livello_confidenza=LivelloConfidenza.MEDIA,
    )
    p = aggiungi_scorta_extra(_base([g]), [g])
    (riga,) = p.righe
    assert riga.scorta_extra == D("1") and riga.quantita == D("3")


def test_scorta_extra_limite_pezzi_conta_solo_la_stessa_catena():
    # Revisione: le uova stanno in Coop (4 pezzi); l'offerta forte è da Lidl con limite 5.
    # Il limite è per scontrino Lidl, quindi i 4 pezzi di Coop non lo consumano.
    o = _offerta(LIDL, "1.00", unita=UnitaBase.PEZZO, limite_pezzi=5)
    g = _gruppo(
        "uova",
        quantita="4",
        unita=UnitaBase.PEZZO,
        offerte={LIDL: [o]},
        pagati={COOP: {Misura.PEZZO: D("2.00")}},
        riferimento="2.00",
        tipo_durata=TipoDurata.NON_DEPERIBILE,
        tasso_consumo=D("0.25"),
        livello_confidenza=LivelloConfidenza.MEDIA,
    )
    base = replace(_base([g]), catene=(COOP, LIDL))
    p = aggiungi_scorta_extra(base, [g])
    scorta = [r for r in p.righe if r.catena is LIDL]
    assert [r.quantita for r in scorta] == [D("4")]


def test_scorta_extra_salta_i_gruppi_senza_scorta():
    g = _pasta_in_offerta(quantita="1")
    p = aggiungi_scorta_extra(_base([g]), [g], senza_scorta=["pasta"])
    (riga,) = p.righe
    assert riga.quantita == D("1") and riga.scorta_extra == D("0")


def test_un_solo_negozio_lo_dice_nella_spiegazione():
    p = ottimizza(
        _latte_e_pasta("0.60", "2.50"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("3"),
        max_negozi=1,
    )
    assert p.catene == (COOP,)
    assert "Un solo negozio, come nelle tue preferenze." in p.spiegazione
    assert not any("Nessun'altra catena" in s for s in p.spiegazione)


def test_scorta_extra_budget_salta_chi_sfora_e_sconto_forte_prima():
    forte = _pasta_in_offerta(offerte={COOP: [_offerta(COOP, "1.00", unita=UnitaBase.KG)]})
    forte = GruppoPerLista(**_campi(forte, group_id="forte", nome="forte", tasso_consumo=D("0.5")))
    debole = _pasta_in_offerta()
    debole = GruppoPerLista(**_campi(debole, group_id="debole", nome="debole"))
    # forte: 7 kg × 1,00 = 7,00 €; debole: 1,4 kg × 1,50 = 2,10 €. Budget 8 €: solo forte.
    p = aggiungi_scorta_extra(_base([forte, debole]), [forte, debole], budget=D("8"))
    assert [r.group_id for r in p.righe] == ["forte"]
    p2 = aggiungi_scorta_extra(_base([forte, debole]), [forte, debole], budget=D("10"))
    assert {r.group_id for r in p2.righe} == {"forte", "debole"}


# --- Testo da copiare ---------------------------------------------------------------------


def test_lista_come_testo_per_catena():
    p = ottimizza(
        _latte_e_pasta("0.60", "2.50"),
        abituale=ABITUALE_COOP,
        risparmio_minimo=D("3"),
        max_negozi=2,
    )
    assert lista_come_testo(p) == "Coop:\n- pasta 4 kg\n\nLidl:\n- latte 10 L"
