"""Pagina `/magazzino`, logica pura (in CI, senza database né NiceGUI): quantità mostrate, stati
e ordine delle voci (ticket 06 di magazzino-lista)."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from spesometro_core import Catena, LivelloConfidenza, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.magazzino import StatoScorta, Stima
from spesometro_db.magazzino import EsitoScadenza, UltimoAcquisto, VoceMagazzino

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.magazzino import testi


@pytest.mark.parametrize(
    ("quantita", "unita_base", "atteso"),
    [
        (Decimal("2"), UnitaBase.L, "≈ 2 L"),
        (Decimal("1.46"), UnitaBase.KG, "≈ 1,5 kg"),
        (Decimal("3.6000"), UnitaBase.L, "≈ 3,6 L"),
        (Decimal("10.04"), UnitaBase.L, "≈ 10 L"),
        (Decimal("1.2"), UnitaBase.PEZZO, "≈ 2 pezzi"),
        (Decimal("0.4"), UnitaBase.PEZZO, "≈ 1 pezzo"),
        # Mai «≈ 0»: una quantità positiva piccola resta visibile.
        (Decimal("0.01"), UnitaBase.KG, "≈ 0,1 kg"),
    ],
)
def test_la_quantita_e_arrotondata_con_la_virgola_e_l_unita(
    quantita: Decimal, unita_base: UnitaBase, atteso: str
) -> None:
    assert testi.testo_quantita(quantita, unita_base) == atteso


def test_al_livello_2_la_quantita_e_senza_il_circa() -> None:
    assert testi.approssimata_al_livello(1)
    assert not testi.approssimata_al_livello(2)
    assert testi.testo_quantita(Decimal("3.43"), UnitaBase.L, approssimata=False) == "3,4 L"
    assert testi.testo_quantita(Decimal("1"), UnitaBase.PEZZO, approssimata=False) == "1 pezzo"


def test_livello_e_confidenza_in_parole() -> None:
    assert testi.testo_livello(2, LivelloConfidenza.ALTA) == "livello 2 · alta"
    assert testi.testo_livello(0, LivelloConfidenza.BASSA) == "livello 0 · bassa"


@pytest.mark.parametrize(
    ("testo", "atteso"),
    [
        ("2026-12-01", date(2026, 12, 1)),
        (" 2026-12-01 ", date(2026, 12, 1)),
        # NiceGUI 4.0: un input svuotato vale `''`; vuoto toglie la scadenza.
        ("", None),
        ("   ", None),
    ],
)
def test_la_scadenza_si_legge_in_iso(testo: str, atteso: date | None) -> None:
    assert testi.data_della_scadenza(testo) == atteso


@pytest.mark.parametrize("testo", ["01/12/2026", "2026-02-30", "20261201", "domani", "2026-1-1"])
def test_una_scadenza_non_valida_solleva(testo: str) -> None:
    with pytest.raises(ValueError):
        testi.data_della_scadenza(testo)


def test_i_messaggi_degli_esiti_della_scadenza() -> None:
    prima = testi.testo_esito_scadenza(EsitoScadenza.PRIMA_DELL_ACQUISTO, date(2026, 11, 24))
    assert prima == "La scadenza non può essere prima dell'ultimo acquisto (24/11/2026)."
    for esito in (
        EsitoScadenza.NON_A_SCADENZA,
        EsitoScadenza.GRUPPO_SCONOSCIUTO,
        EsitoScadenza.SENZA_ACQUISTI,
    ):
        assert testi.testo_esito_scadenza(esito, date(2026, 11, 24))


@pytest.mark.parametrize(
    ("stato", "atteso"),
    [
        (StatoScorta.IN_CASA, "in casa"),
        (StatoScorta.PROBABILMENTE_FINITO, "probabilmente finito"),
        (StatoScorta.NON_STIMABILE, "consumo non ancora stimabile"),
    ],
)
def test_lo_stato_si_dice_in_parole(stato: StatoScorta, atteso: str) -> None:
    assert testi.testo_stato(stato) == atteso


OGGI = date(2026, 11, 25)


def _voce(
    nome: str,
    *,
    comprato: date,
    durata: int | None = 7,
    tipo_durata: TipoDurata = TipoDurata.DURATA_STIMATA,
) -> VoceMagazzino:
    """Una voce al livello 0, comprata `comprato`, «in casa» per `durata` giorni."""
    return VoceMagazzino(
        group_id=uuid.uuid5(uuid.NAMESPACE_DNS, nome),
        nome_gruppo=nome,
        unita_base=UnitaBase.L,
        tipo_durata=tipo_durata,
        stima=Stima(
            livello=0,
            livello_confidenza=LivelloConfidenza.BASSA,
            data_ultimo_acquisto=comprato,
            quantita_ultimo_acquisto=Decimal("1"),
            tasso_consumo=None,
            durata_stimata_giorni=durata,
        ),
        numero_acquisti=1,
        ultimo_acquisto=UltimoAcquisto(
            catena=Catena.LIDL,
            nome_prodotto=nome,
            marca=None,
            dimensione_originale_quantita=None,
            dimensione_originale_unita=None,
            unita_di_vendita=UnitaDiVendita.PEZZO,
            quantita=Decimal("1"),
        ),
        non_rivisto=False,
    )


def test_prima_i_finiti_poi_in_casa_per_fine_stimata_in_fondo_i_non_stimabili() -> None:
    finiti = [_voce(n, comprato=date(2026, 11, 10)) for n in ("zucchero", "acqua")]
    # yogurt finisce il 27/11, latte, burro e mele il 29/11.
    yogurt = _voce("yogurt", comprato=date(2026, 11, 20))
    pari = [_voce(n, comprato=date(2026, 11, 22)) for n in ("mele", "latte", "burro")]
    non_stimabili = [
        _voce(n, comprato=date(2026, 11, 1), durata=None, tipo_durata=TipoDurata.NON_DEPERIBILE)
        for n in ("sale", "pasta")
    ]

    ordinate = testi.voci_in_ordine([*non_stimabili, *pari, yogurt, *finiti], oggi=OGGI)

    assert [voce.nome_gruppo for voce, _ in ordinate] == [
        "acqua", "zucchero", "yogurt", "burro", "latte", "mele", "pasta", "sale",
    ]  # fmt: skip
    assert [scorta.stato for _, scorta in ordinate][:3] == [
        StatoScorta.PROBABILMENTE_FINITO, StatoScorta.PROBABILMENTE_FINITO, StatoScorta.IN_CASA,
    ]  # fmt: skip


def test_la_data_dell_ultimo_acquisto_e_all_italiana() -> None:
    assert testi.testo_ultimo_acquisto(date(2026, 11, 3)) == "ultimo acquisto: 03/11/2026"


def test_tre_sezioni_e_titolo_dai_dati() -> None:
    finiti = [_voce(n, comprato=date(2026, 11, 10)) for n in ("zucchero", "acqua")]
    yogurt = _voce("yogurt", comprato=date(2026, 11, 20))  # finisce il 27/11: entro 7 giorni
    riso = _voce("riso", comprato=OGGI, durata=30)
    sale = _voce(
        "sale", comprato=date(2026, 11, 1), durata=None, tipo_durata=TipoDurata.NON_DEPERIBILE
    )
    righe = testi.voci_in_ordine([sale, riso, yogurt, *finiti], oggi=OGGI)

    sezioni = testi.sezioni(righe, oggi=OGGI)

    assert [(nome, [v.nome_gruppo for v, _ in r]) for nome, r in sezioni] == [
        ("Probabilmente finito", ["acqua", "zucchero"]),
        ("Finisce entro 7 giorni", ["yogurt"]),
        ("In casa", ["riso", "sale"]),
    ]
    assert testi.titolo_magazzino(righe, oggi=OGGI) == "2 probabilmente finiti, 1 in esaurimento"


def test_titolo_senza_niente_che_finisce_e_al_singolare() -> None:
    riso = testi.voci_in_ordine([_voce("riso", comprato=OGGI, durata=30)], oggi=OGGI)
    assert testi.titolo_magazzino(riso, oggi=OGGI) == "Niente sta finendo"
    assert testi.sezioni(riso, oggi=OGGI)[0][0] == "In casa"
    acqua = testi.voci_in_ordine([_voce("acqua", comprato=date(2026, 11, 10))], oggi=OGGI)
    assert testi.titolo_magazzino(acqua, oggi=OGGI) == "1 probabilmente finito"


@pytest.mark.parametrize(
    ("nome", "atteso"),
    [
        ("Pesto 350 g", "l'ultima volta: Pesto 350 g × 2"),
        ("Pesto 350g", "l'ultima volta: Pesto 350g × 2"),
        ("Pesto", "l'ultima volta: Pesto 350 g × 2"),
        # Rifiniture 12: un formato diverso già nel nome (6x1,5 L contro 9 L) basta.
        ("Acqua naturale 6x1,5 L", "l'ultima volta: Acqua naturale 6x1,5 L × 2"),
        ("Uova 6 pz", "l'ultima volta: Uova 6 pz × 2"),
        ("Pesto alla genovese", "l'ultima volta: Pesto alla genovese 350 g × 2"),
    ],
)
def test_il_promemoria_non_ripete_il_formato_gia_nel_nome(nome: str, atteso: str) -> None:
    ultimo = UltimoAcquisto(
        catena=Catena.LIDL,
        nome_prodotto=nome,
        marca=None,
        dimensione_originale_quantita=Decimal("350"),
        dimensione_originale_unita="g",
        unita_di_vendita=UnitaDiVendita.PEZZO,
        quantita=Decimal("2"),
    )

    assert testi.testo_promemoria(ultimo) == atteso


def test_mostra_le_altre_conta_solo_le_righe_nascoste() -> None:
    assert testi.testo_mostra_altre(1) == "Mostra l'altra voce"
    assert testi.testo_mostra_altre(4) == "Mostra le altre 4 voci"
