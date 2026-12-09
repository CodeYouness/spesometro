"""Generatore delle famiglie simulate e metriche contro la verità (eval-finale 03 e 05)."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from spesometro_core import Catena
from spesometro_eval.corsa_simulatore import (
    EsitoFamiglia,
    PredizioneSimulatore,
    PropostaLetta,
    RigaLetta,
    VerdettoLetto,
    VoceLetta,
)
from spesometro_eval.report_simulatore import sezione_semi
from spesometro_eval.scorer_simulatore import (
    MetricheMagazzino,
    carrello_famiglia,
    metriche_magazzino,
    metriche_verdetto,
)
from spesometro_eval.simulatore import famiglie

OGGI = date(2026, 12, 8)
MARCHE_REALI = ("barilla", "mulino bianco", "parmalat", "granarolo", "lavazza")


def test_stesso_seme_stesse_famiglie_seme_diverso_famiglie_diverse() -> None:
    a, b = famiglie(7, 3, OGGI), famiglie(7, 3, OGGI)
    assert [f.scenario for f in a] == [f.scenario for f in b]
    assert [f.verita for f in a] == [f.verita for f in b]
    c = famiglie(8, 3, OGGI)
    assert [f.scenario.scontrini for f in a] != [f.scenario.scontrini for f in c]


def test_id_diversi_tra_famiglie() -> None:
    fam = famiglie(1, 5, OGGI)
    gruppi = [g.id for f in fam for g in f.scenario.gruppi]
    righe = [r.id for f in fam for s in f.scenario.scontrini for r in s.righe]
    assert len(gruppi) == len(set(gruppi)) and len(righe) == len(set(righe))


def test_verita_coerente_con_gli_scontrini() -> None:
    for f in famiglie(1, 10, OGGI):
        inizio = OGGI - timedelta(days=120)
        for s in f.scenario.scontrini:
            assert inizio <= s.data_ora.date() < OGGI
            assert s.totale == sum(r.prezzo - r.sconto for r in s.righe)
        acquisti: dict[uuid.UUID, int] = {}
        for s in f.scenario.scontrini:
            for r in s.righe:
                acquisti[r.product_id] = acquisti.get(r.product_id, 0) + 1
        prodotti = {p.id: p.group_id for p in f.scenario.prodotti}
        per_gruppo = {prodotti[p]: n for p, n in acquisti.items()}
        assert per_gruppo == {g: v.acquisti for g, v in f.verita.gruppi.items()}
        for v in f.verita.gruppi.values():
            assert v.scorta >= 0
            assert (v.fine <= OGGI) == v.finito
            assert v.tasso > 0


def test_varieta_sufficiente_per_le_metriche() -> None:
    fam = famiglie(1, 20, OGGI)
    gruppi = [v for f in fam for v in f.verita.gruppi.values()]
    assert any(v.acquisti == 1 for v in gruppi) and any(v.acquisti >= 4 for v in gruppi)
    assert 0.05 < sum(v.finito for v in gruppi) / len(gruppi) < 0.5
    offerte = [o for f in fam for o in f.verita.offerte.values()]
    assert any(o.conviene for o in offerte) and any(not o.conviene for o in offerte)
    assert any(o.serve_carta for o in offerte) and any(o.group_id is None for o in offerte)
    assert len({f.verita.abituale for f in fam}) >= 3


def test_nessuna_marca_reale() -> None:
    testi = [
        r.testo_grezzo.lower()
        for f in famiglie(1, 20, OGGI)
        for s in f.scenario.scontrini
        for r in s.righe
    ]
    assert not any(m in t for t in testi for m in MARCHE_REALI)


def _esito_vuoto(indice: int) -> EsitoFamiglia:
    return EsitoFamiglia(indice=indice, magazzino=[], verdetti=[], proposte=[])


def test_metriche_del_magazzino_su_casi_scritti_a_mano() -> None:
    f = famiglie(1, 1, OGGI)[0]
    finiti = [v for v in f.verita.gruppi.values() if v.finito]
    in_casa = [v for v in f.verita.gruppi.values() if not v.finito]
    voci = [
        VoceLetta(
            group_id=finiti[0].group_id,
            livello=2,
            stato="probabilmente_finito",
            fine_stimata=finiti[0].fine + timedelta(days=2),
        ),
        VoceLetta(
            group_id=in_casa[0].group_id, livello=2, stato="probabilmente_finito", fine_stimata=None
        ),
        VoceLetta(group_id=in_casa[1].group_id, livello=1, stato="in_casa", fine_stimata=None),
        VoceLetta(
            group_id=in_casa[2].group_id, livello=0, stato="non_stimabile", fine_stimata=None
        ),
    ]
    esito = EsitoFamiglia(indice=0, magazzino=voci, verdetti=[], proposte=[])

    righe = {m.livello: m for m in metriche_magazzino([f], [esito])}

    assert (righe["2"].veri_positivi, righe["2"].falsi_positivi) == (1, 1)
    assert righe["2"].precision == 0.5 and righe["2"].recall == 1.0
    assert righe["2"].errori_giorni == [2]
    assert righe["1"].accuratezza == 1.0
    assert righe["0"].non_stimabili == 1 and righe["0"].accuratezza is None
    assert righe["tutti"].gruppi == 4
    # Rifiniture 13: baseline «mai finito» (dice sempre «in casa») sugli stessi gruppi
    # stimabili: giusta sui 2 davvero in casa su 3; fine stimata entro ±3 giorni: 1 su 1.
    assert righe["tutti"].accuratezza_mai_finito == 2 / 3
    assert righe["2"].accuratezza_mai_finito == 0.5
    assert righe["2"].fine_entro_3_giorni == 1.0
    assert righe["1"].fine_entro_3_giorni is None


def test_fine_entro_3_giorni_conta_il_margine_incluso() -> None:
    m = MetricheMagazzino("tutti", errori_giorni=[0, 3, 4, 10])
    assert m.fine_entro_3_giorni == 0.5


def test_metriche_del_verdetto_su_casi_scritti_a_mano() -> None:
    f = famiglie(1, 1, OGGI)[0]
    offerte = [o for o in f.verita.offerte.values() if o.group_id is not None]
    vera = next(o for o in offerte if o.conviene)
    falsa = next(o for o in offerte if not o.conviene)
    verdetti = [
        VerdettoLetto(offer_id=vera.offer_id, etichetta="conviene", scarto=None, riferimento=None),
        VerdettoLetto(offer_id=falsa.offer_id, etichetta="conviene", scarto=None, riferimento=None),
        VerdettoLetto(
            offer_id=offerte[-1].offer_id,
            etichetta="storico_insufficiente",
            scarto=None,
            riferimento=None,
        ),
    ]
    esito = EsitoFamiglia(indice=0, magazzino=[], verdetti=verdetti, proposte=[])

    m = metriche_verdetto([f], [esito])

    assert (m.offerte, m.con_riferimento) == (3, 2)
    assert (m.veri_positivi, m.falsi_positivi, m.falsi_negativi) == (1, 1, 0)
    assert m.precision == 0.5


def test_carrello_costa_ai_prezzi_veri() -> None:
    f = famiglie(1, 1, OGGI)[0]
    v = f.verita
    g = next(iter(v.gruppi.values()))
    altra = next(c for c in Catena if c is not v.abituale)
    proposta = PropostaLetta(
        soglia=Decimal(0),
        abituale=v.abituale,
        catene=[v.abituale, altra],
        righe=[
            RigaLetta(
                group_id=g.group_id,
                quantita=Decimal(2),
                catena=altra,
                costo=None,
                scorta_extra=Decimal(0),
            )
        ],
        risparmio=Decimal(1),
    )

    c = carrello_famiglia(f, proposta)

    assert c.costo_abituale == (2 * v.prezzo_vero(g.group_id, v.abituale)).quantize(Decimal("0.01"))
    assert c.costo_proposta == (2 * v.prezzo_vero(g.group_id, altra)).quantize(Decimal("0.01"))
    assert c.negozi == 2 and c.abituale_giusta


def _predizione_con_un_finito(seme: int, *, detto_finito: bool) -> PredizioneSimulatore:
    f = famiglie(seme, 1, OGGI)[0]
    finito = next(v for v in f.verita.gruppi.values() if v.finito)
    voce = VoceLetta(
        group_id=finito.group_id,
        livello=2,
        stato="probabilmente_finito" if detto_finito else "in_casa",
        fine_stimata=finito.fine + timedelta(days=1 if detto_finito else 9),
    )
    return PredizioneSimulatore(
        seme=seme,
        famiglie=1,
        oggi=OGGI,
        esiti=[EsitoFamiglia(indice=0, magazzino=[voce], verdetti=[], proposte=[])],
    )


def test_sezione_dei_semi_con_media_e_deviazione() -> None:
    semi = [
        _predizione_con_un_finito(1, detto_finito=True),
        _predizione_con_un_finito(3, detto_finito=False),
    ]

    testo = "\n".join(sezione_semi(semi))

    assert "2 semi (1, 3)" in testo
    assert "| Magazzino: accuratezza «finito sì/no» (%) | 50,0 ± 70,7 (0,0–100,0, 2 semi) |" in (
        testo
    )
    assert "| Magazzino: baseline «mai finito» (%) | 0,0 ± 0,0 (0,0–0,0, 2 semi) |" in testo
    assert "| Magazzino: fine stimata entro ±3 giorni (%) | 50,0 ± 70,7" in testo
    # Nessun verdetto né proposta nelle predizioni finte: celle senza valori.
    assert "| Verdetto: precision «conviene» (%) | n/d |" in testo
