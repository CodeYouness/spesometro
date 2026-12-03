"""Decisioni del matching come funzioni pure (spec matching-catalogo, ticket 05).

Le soglie attese sono quelle provvisorie della spec e dell'ADR 0021 (alta 0,85, bassa 0,40),
scritte qui come letterali: se la calibrazione (ticket 21) le cambia, questi test vanno
aggiornati insieme.
"""

import inspect
import subprocess
import sys
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from spesometro_core.decisione_matching import (
    Candidato,
    FormatoProdotto,
    FormatoRiga,
    Passo,
    candidati_ammessi,
    chiave_gruppo_nuovo,
    compatibile,
    compatibile_per_peso,
    confidenza_alias,
    decidi_passo,
    formato_della_riga,
    gruppo_ammissibile,
    riduci_candidati,
    stesso_formato,
)
from spesometro_core.enumerazioni import Catena, StatoProvenienza, UnitaBase
from spesometro_core.normalizzazione import normalizza_riga


def _candidato(somiglianza: str, product_id: UUID | None = None) -> Candidato:
    return Candidato(product_id=product_id or uuid4(), somiglianza=Decimal(somiglianza))


@pytest.mark.parametrize(
    ("somiglianza", "passo_atteso"),
    [
        ("1.000", Passo.TRIGRAMMI),
        ("0.850", Passo.TRIGRAMMI),
        ("0.849", Passo.MODELLO_CANDIDATI),
        ("0.400", Passo.MODELLO_CANDIDATI),
        ("0.399", Passo.MODELLO_NUOVO),
        ("0.000", Passo.MODELLO_NUOVO),
    ],
)
def test_il_passo_dipende_dalla_somiglianza_del_primo_candidato(
    somiglianza: str, passo_atteso: Passo
) -> None:
    decisione = decidi_passo([_candidato(somiglianza), _candidato("0.100")])

    assert decisione.passo is passo_atteso


@pytest.mark.parametrize(
    ("da_postgres", "passo_atteso"),
    [
        (0.8500000238418579, Passo.TRIGRAMMI),  # `real` di pg_trgm per 0,85
        (0.85, Passo.TRIGRAMMI),  # come double è 0,8499999…
        (0.8480000495910645, Passo.MODELLO_CANDIDATI),
        (0.4000000059604645, Passo.MODELLO_CANDIDATI),
        (0.4, Passo.MODELLO_CANDIDATI),
        (0.39899998903274536, Passo.MODELLO_NUOVO),
    ],
)
def test_la_somiglianza_di_pg_trgm_si_confronta_alla_precisione_della_confidenza(
    da_postgres: float, passo_atteso: Passo
) -> None:
    candidato = Candidato.da_trigrammi(uuid4(), da_postgres)

    assert decidi_passo([candidato]).passo is passo_atteso


def test_la_confidenza_da_trigrammi_ha_tre_decimali_come_la_colonna() -> None:
    candidato = Candidato.da_trigrammi(uuid4(), 0.8500000238418579)

    assert decidi_passo([candidato]).confidenza == Decimal("0.850")


def test_un_prodotto_trovato_da_alias_e_da_nome_conta_una_volta_con_la_più_alta() -> None:
    latte, yogurt = uuid4(), uuid4()
    dagli_alias = [_candidato("0.700", latte), _candidato("0.550", yogurt)]
    dai_nomi = [_candidato("0.900", latte), _candidato("0.300", yogurt)]

    candidati = riduci_candidati(dagli_alias + dai_nomi)

    assert candidati == [_candidato("0.900", latte), _candidato("0.550", yogurt)]


def test_oltre_dieci_prodotti_restano_i_primi_dieci_per_somiglianza() -> None:
    prodotti = [uuid4() for _ in range(12)]
    # Somiglianze 0,01…0,12 in ordine sparso: restano le dieci più alte, dalla più alta.
    ordine_sparso = [5, 11, 0, 7, 2, 9, 4, 10, 1, 8, 3, 6]
    trovati = [_candidato(f"0.{i + 1:02d}0", prodotti[i]) for i in ordine_sparso]

    candidati = riduci_candidati(trovati)

    assert [c.product_id for c in candidati] == [prodotti[i] for i in range(11, 1, -1)]
    assert candidati[0].somiglianza == Decimal("0.120")
    assert candidati[-1].somiglianza == Decimal("0.030")


def test_un_alias_rivisto_abbina_con_confidenza_uno_anche_se_ne_aveva_una_più_bassa() -> None:
    assert confidenza_alias(StatoProvenienza.RIVISTO, Decimal("0.620")) == Decimal(1)
    assert confidenza_alias(StatoProvenienza.RIVISTO, None) == Decimal(1)


def test_un_alias_auto_abbina_con_la_sua_confidenza() -> None:
    assert confidenza_alias(StatoProvenienza.AUTO, Decimal("0.730")) == Decimal("0.730")


@pytest.mark.parametrize(
    ("stato", "confidenza"),
    [(StatoProvenienza.RIFIUTATO, Decimal("0.900")), (StatoProvenienza.AUTO, None)],
)
def test_un_alias_rifiutato_o_auto_senza_confidenza_non_abbina(
    stato: StatoProvenienza, confidenza: Decimal | None
) -> None:
    with pytest.raises(ValueError):
        confidenza_alias(stato, confidenza)


@pytest.mark.parametrize(
    "unita_base",
    [UnitaBase.L, UnitaBase.KG, UnitaBase.PEZZO],
)
def test_il_gruppo_con_la_stessa_unita_base_è_ammesso(unita_base: UnitaBase) -> None:
    assert gruppo_ammissibile(unita_base_prodotto=unita_base, unita_base_gruppo=unita_base)


def test_il_formato_non_è_un_criterio_di_gruppo() -> None:
    # Latte da 0,5 L, 1 L e 6 × 1 L nello stesso gruppo «latte parzialmente scremato UHT»: la
    # regola guarda solo la `unità_base`, il formato non entra (ADR 0021 punto 7).
    assert "formato" not in inspect.signature(gruppo_ammissibile).parameters
    assert "dimensione" not in inspect.signature(gruppo_ammissibile).parameters
    assert gruppo_ammissibile(unita_base_prodotto=UnitaBase.L, unita_base_gruppo=UnitaBase.L)


@pytest.mark.parametrize(
    ("prodotto", "gruppo"),
    [
        (UnitaBase.KG, UnitaBase.PEZZO),  # mele a peso nel gruppo delle mele a pezzo
        (UnitaBase.L, UnitaBase.KG),
        (UnitaBase.PEZZO, UnitaBase.L),
    ],
)
def test_il_gruppo_con_unita_base_diversa_rende_la_riga_non_valida(
    prodotto: UnitaBase, gruppo: UnitaBase
) -> None:
    assert not gruppo_ammissibile(unita_base_prodotto=prodotto, unita_base_gruppo=gruppo)


@pytest.mark.parametrize(
    "variante",
    [
        "Latte parzialmente scremato UHT",
        "LATTE PARZIALMENTE SCREMATO UHT",
        "  latte   parzialmente scremato  uht ",
        "Latte parzialmente-scremato, UHT.",
        "latte\tparzialmente scremato\nUHT",
    ],
)
def test_gruppi_nuovi_che_differiscono_per_maiuscole_spazi_o_punteggiatura_sono_lo_stesso(
    variante: str,
) -> None:
    assert chiave_gruppo_nuovo(variante) == chiave_gruppo_nuovo("latte parzialmente scremato uht")


def test_le_sigle_con_o_senza_punti_danno_la_stessa_chiave() -> None:
    assert chiave_gruppo_nuovo("Latte P.S. UHT") == chiave_gruppo_nuovo("latte PS uht")


@pytest.mark.parametrize(
    ("uno", "altro"),
    [
        ("Latte parzialmente scremato UHT", "Latte intero UHT"),
        ("Latte parzialmente scremato UHT", "Latte parzialmente scremato fresco"),
        ("Caffè macinato", "Caffè in grani"),
    ],
)
def test_gruppi_nuovi_con_nomi_diversi_restano_distinti(uno: str, altro: str) -> None:
    assert chiave_gruppo_nuovo(uno) != chiave_gruppo_nuovo(altro)


def test_le_decisioni_non_caricano_web_db_né_sdk() -> None:
    codice = (
        "import sys; import spesometro_core.decisione_matching; "
        "print([m for m in ('nicegui', 'fastapi', 'sqlalchemy', 'asyncpg', 'psycopg', 'httpx2',"
        " 'anthropic', 'mistralai') if m in sys.modules])"
    )
    risultato = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True)

    assert risultato.returncode == 0, risultato.stderr
    assert risultato.stdout.strip() == "[]"


def test_senza_candidati_il_modello_propone_un_prodotto_nuovo() -> None:
    decisione = decidi_passo([])

    assert decisione.passo is Passo.MODELLO_NUOVO
    assert decisione.product_id is None


def test_sopra_soglia_alta_va_al_primo_candidato_con_la_somiglianza_come_confidenza() -> None:
    primo = uuid4()

    decisione = decidi_passo([_candidato("0.910", primo), _candidato("0.870")])

    assert decisione.product_id == primo
    assert decisione.confidenza == Decimal("0.910")


def test_nella_zona_grigia_nessun_prodotto_è_scelto_dalla_decisione() -> None:
    decisione = decidi_passo([_candidato("0.600")])

    assert decisione.product_id is None
    assert decisione.confidenza is None


# Compatibilità tra riga e prodotto già in catalogo (revisione della feature).

A_PESO = FormatoRiga(a_peso=True)
SENZA_FORMATO = FormatoRiga(a_peso=False)
LATTE_MEZZO_LITRO = FormatoRiga(a_peso=False, unita_base=UnitaBase.L, dimensione=Decimal("0.5"))

PESO_VARIABILE = FormatoProdotto(peso_variabile=True, unita_base=UnitaBase.KG, dimensione_base=None)
CONFEZIONE_MEZZO_KG = FormatoProdotto(
    peso_variabile=False, unita_base=UnitaBase.KG, dimensione_base=Decimal("0.500")
)
LATTE_UN_LITRO = FormatoProdotto(
    peso_variabile=False, unita_base=UnitaBase.L, dimensione_base=Decimal("1.000")
)
LATTE_MEZZO_LITRO_PRODOTTO = FormatoProdotto(
    peso_variabile=False, unita_base=UnitaBase.L, dimensione_base=Decimal("0.500")
)
SENZA_UNITA = FormatoProdotto(peso_variabile=False, unita_base=None, dimensione_base=None)


def test_la_riga_dice_se_e_a_peso_e_che_formato_ha() -> None:
    assert formato_della_riga(normalizza_riga("BANANE", Catena.LIDL, Decimal("1.250"))) == A_PESO
    assert formato_della_riga(normalizza_riga("BANANE", Catena.LIDL, Decimal(1))) == SENZA_FORMATO
    assert (
        formato_della_riga(normalizza_riga("LATTE PS UHT 0,5L", Catena.LIDL, Decimal(1)))
        == LATTE_MEZZO_LITRO
    )


@pytest.mark.parametrize(
    ("riga", "prodotto", "atteso"),
    [
        # Una riga a peso va solo a prodotti a peso variabile.
        (A_PESO, PESO_VARIABILE, True),
        (A_PESO, CONFEZIONE_MEZZO_KG, False),
        # Una riga con un formato stampato è una confezione: mai a peso variabile.
        (LATTE_MEZZO_LITRO, PESO_VARIABILE, False),
        (LATTE_MEZZO_LITRO, LATTE_UN_LITRO, True),
        # Quantità intera senza formato: lo dice il prodotto (ADR 0021 punto 9).
        (SENZA_FORMATO, PESO_VARIABILE, True),
        (SENZA_FORMATO, CONFEZIONE_MEZZO_KG, True),
    ],
)
def test_compatibilita_per_peso(riga: FormatoRiga, prodotto: FormatoProdotto, atteso: bool) -> None:
    assert compatibile_per_peso(riga, prodotto) is atteso


@pytest.mark.parametrize(
    ("riga", "prodotto", "atteso"),
    [
        (A_PESO, PESO_VARIABILE, True),
        (A_PESO, CONFEZIONE_MEZZO_KG, False),
        (LATTE_MEZZO_LITRO, LATTE_UN_LITRO, True),
        (LATTE_MEZZO_LITRO, CONFEZIONE_MEZZO_KG, False),
        (LATTE_MEZZO_LITRO, SENZA_UNITA, True),
        (SENZA_FORMATO, CONFEZIONE_MEZZO_KG, True),
    ],
)
def test_compatibilita_per_peso_e_unita(
    riga: FormatoRiga, prodotto: FormatoProdotto, atteso: bool
) -> None:
    assert compatibile(riga, prodotto) is atteso


@pytest.mark.parametrize(
    ("riga", "prodotto", "atteso"),
    [
        (LATTE_MEZZO_LITRO, LATTE_MEZZO_LITRO_PRODOTTO, True),
        (LATTE_MEZZO_LITRO, LATTE_UN_LITRO, False),
        (LATTE_MEZZO_LITRO, SENZA_UNITA, False),
        (LATTE_MEZZO_LITRO, PESO_VARIABILE, False),
        (SENZA_FORMATO, LATTE_UN_LITRO, True),
        (A_PESO, PESO_VARIABILE, True),
        (A_PESO, CONFEZIONE_MEZZO_KG, False),
    ],
)
def test_per_l_abbinamento_automatico_serve_lo_stesso_formato(
    riga: FormatoRiga, prodotto: FormatoProdotto, atteso: bool
) -> None:
    assert stesso_formato(riga, prodotto) is atteso


def test_un_candidato_sopra_soglia_alta_di_un_altro_formato_va_al_modello() -> None:
    un_litro, mezzo = uuid4(), uuid4()
    candidati = [Candidato(un_litro, Decimal("0.900"))]
    formati = {un_litro: LATTE_UN_LITRO}

    ammessi = candidati_ammessi(candidati, LATTE_MEZZO_LITRO, formati)

    assert ammessi.compatibili == (Candidato(un_litro, Decimal("0.900")),)
    assert ammessi.automatici == frozenset()
    assert decidi_passo(ammessi.compatibili, automatici=ammessi.automatici).passo is (
        Passo.MODELLO_CANDIDATI
    )
    # Con lo stesso formato tra i candidati, sopra soglia, vince quello.
    candidati.append(Candidato(mezzo, Decimal("0.870")))
    formati[mezzo] = LATTE_MEZZO_LITRO_PRODOTTO
    ammessi = candidati_ammessi(candidati, LATTE_MEZZO_LITRO, formati)
    decisione = decidi_passo(ammessi.compatibili, automatici=ammessi.automatici)
    assert (decisione.passo, decisione.product_id) == (Passo.TRIGRAMMI, mezzo)


def test_un_candidato_incompatibile_per_peso_non_va_al_modello() -> None:
    confezione, sconosciuto = uuid4(), uuid4()
    candidati = [Candidato(confezione, Decimal("0.950")), Candidato(sconosciuto, Decimal("0.6"))]

    ammessi = candidati_ammessi(candidati, A_PESO, {confezione: CONFEZIONE_MEZZO_KG})

    # Il prodotto senza formato noto (non dell'utente) non è candidato.
    assert ammessi.compatibili == ()
    assert decidi_passo(ammessi.compatibili, automatici=ammessi.automatici).passo is (
        Passo.MODELLO_NUOVO
    )


def test_senza_automatici_vale_la_regola_di_sempre() -> None:
    primo = _candidato("0.900")
    assert decidi_passo([primo]).passo is Passo.TRIGRAMMI
    assert decidi_passo([primo], automatici=frozenset()).passo is Passo.MODELLO_CANDIDATI
    assert decidi_passo([_candidato("0.300")], automatici=frozenset()).passo is (
        Passo.MODELLO_NUOVO
    )
