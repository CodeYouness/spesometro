"""Chiamata al modello del matching: seam pubblico `decidi_righe` con un `ProviderFinto`.

Le righe sono sintetiche: mai righe di scontrini reali (ADR 0011). Nella risposta il modello
indica i candidati con gli id brevi che gli sono stati mostrati (`p1`, `g1`...): i test li
leggono dall'ingresso della chiamata, come farebbe il modello.
"""

import json
import subprocess
import sys
import uuid
from datetime import date, time
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core.categorie import Categoria
from spesometro_core.enumerazioni import Attributo, Catena, TipoDurata, UnitaBase, UnitaDiVendita
from spesometro_core.matching_modello import (
    RIGHE_PER_BLOCCO,
    VERSIONE_PROMPT_MATCHING,
    CandidatoProdotto,
    DimensioneBase,
    GruppoCandidato,
    GruppoNuovo,
    MotivoRigaNonValida,
    ProdottoNuovo,
    RigaDaDecidere,
    RigaNonValida,
    SceltaCandidato,
    decidi_righe,
    json_schema_risposta_matching,
)
from spesometro_core.provider.base import MotivoArresto, RispostaProvider
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_core.provider.schema import adatta_schema
from spesometro_core.scontrino import RigaScontrino, Scontrino

LATTE_INTERO = uuid.uuid4()
GRUPPO_LATTE = GruppoCandidato(
    id=uuid.uuid4(),
    nome="latte intero UHT",
    categoria=Categoria.LATTE_E_PANNA,
    unita_base=UnitaBase.L,
)


def _riga(testo: str, *candidati: CandidatoProdotto) -> RigaDaDecidere:
    return RigaDaDecidere(
        testo_grezzo=testo,
        testo_normalizzato=testo.lower(),
        catena=Catena.LIDL,
        dimensione=None,
        candidati=candidati,
    )


def _candidato_latte() -> CandidatoProdotto:
    return CandidatoProdotto(
        id=LATTE_INTERO,
        nome="Latte intero UHT",
        marca="Esempio",
        dimensione=None,
        gruppo_id=GRUPPO_LATTE.id,
    )


def _ingresso(chiamata: Any) -> dict[str, Any]:
    """I dati mandati al modello: il JSON che segue l'ultima riga `DATI:` del prompt."""
    return json.loads(chiamata.prompt.rsplit("DATI:\n", 1)[1])


def _id_candidato(ingresso: dict[str, Any], numero_riga: int, nome: str) -> str:
    riga = next(r for r in ingresso["righe"] if r["riga"] == numero_riga)
    return next(c["id"] for c in riga["candidati"] if c["nome"] == nome)


async def test_una_riga_che_sceglie_un_candidato_e_una_decisione_valida() -> None:
    risposta = {
        "righe": [{"riga": 1, "prodotto_id": "p1", "prodotto_nuovo": None, "confidenza": 0.8}]
    }
    provider = ProviderFinto([risposta_finta(risposta)])

    esito = await decidi_righe(
        provider, [_riga("LATTE INT UHT", _candidato_latte())], [GRUPPO_LATTE]
    )

    assert _id_candidato(_ingresso(provider.chiamate[0]), 1, "Latte intero UHT") == "p1"
    assert esito.decisioni == (
        SceltaCandidato(prodotto_id=LATTE_INTERO, confidenza=Decimal("0.8")),
    )
    assert esito.versione_prompt == VERSIONE_PROMPT_MATCHING == "matching-v1"


def _prodotto_nuovo(**altri: Any) -> dict[str, Any]:
    return {
        "nome": "Mozzarella",
        "marca": None,
        "unita_di_vendita": "pezzo",
        "dimensione": 0.125,
        "unita_base": "kg",
        "categoria": "formaggi",
        "attributi": ["lattosio"],
        "gruppo_id": None,
        "gruppo_nuovo": {"nome": "mozzarella", "tipo_durata": "durata_stimata"},
        **altri,
    }


def _riga_risposta(numero: int, **altri: Any) -> dict[str, Any]:
    return {"riga": numero, "prodotto_id": None, "prodotto_nuovo": None, "confidenza": 0.9, **altri}


async def test_una_scelta_e_un_prodotto_nuovo_con_gruppo_nuovo_sono_due_decisioni_valide() -> None:
    risposta = {
        "righe": [
            _riga_risposta(1, prodotto_id="p1", confidenza=0.95),
            _riga_risposta(2, prodotto_nuovo=_prodotto_nuovo(), confidenza=0.6),
        ]
    }
    provider = ProviderFinto([risposta_finta(risposta)])

    esito = await decidi_righe(
        provider,
        [_riga("LATTE INT UHT", _candidato_latte()), _riga("MOZZARELLA")],
        [GRUPPO_LATTE],
    )

    assert esito.decisioni == (
        SceltaCandidato(prodotto_id=LATTE_INTERO, confidenza=Decimal("0.95")),
        ProdottoNuovo(
            nome="Mozzarella",
            marca=None,
            unita_di_vendita=UnitaDiVendita.PEZZO,
            dimensione=Decimal("0.125"),
            dimensione_stimata=True,  # non letta dalla regex: la propone il modello
            unita_base=UnitaBase.KG,
            categoria=Categoria.FORMAGGI,
            attributi=frozenset({Attributo.LATTOSIO}),
            gruppo=GruppoNuovo(
                nome="mozzarella",
                categoria=Categoria.FORMAGGI,
                tipo_durata=TipoDurata.DURATA_STIMATA,
                durata_tipica_giorni=14,  # ereditata dalla categoria
            ),
            confidenza=Decimal("0.6"),
        ),
    )


async def test_un_prodotto_nuovo_in_un_gruppo_candidato_porta_l_id_del_gruppo() -> None:
    nuovo = _prodotto_nuovo(
        nome="Latte parzialmente scremato",
        dimensione=None,
        unita_base="L",
        categoria="latte e panna",
        gruppo_id="g1",
        gruppo_nuovo=None,
    )
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [_riga("LATTE PS")], [GRUPPO_LATTE])

    assert _ingresso(provider.chiamate[0])["gruppi"] == [
        {"id": "g1", "nome": "latte intero UHT", "categoria": "latte e panna", "unita_base": "L"}
    ]
    [decisione] = esito.decisioni
    assert isinstance(decisione, ProdottoNuovo)
    assert decisione.gruppo == GRUPPO_LATTE.id
    assert decisione.dimensione is None and decisione.dimensione_stimata is False


async def test_la_dimensione_letta_dalla_regex_vince_e_non_e_stimata() -> None:
    riga = RigaDaDecidere(
        testo_grezzo="PASSATA 700G",
        testo_normalizzato="passata 700 g",
        catena=Catena.COOP,
        dimensione=DimensioneBase(Decimal("0.7"), UnitaBase.KG),
    )
    nuovo = _prodotto_nuovo(
        nome="Passata",
        dimensione=0.5,
        categoria="conserve e sughi",
        gruppo_nuovo={"nome": "passata", "tipo_durata": "non_deperibile"},
    )
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [riga], [])

    [decisione] = esito.decisioni
    assert isinstance(decisione, ProdottoNuovo)
    assert (decisione.dimensione, decisione.dimensione_stimata) == (Decimal("0.7"), False)
    assert decisione.gruppo == GruppoNuovo(
        nome="passata",
        categoria=Categoria.CONSERVE_E_SUGHI,
        tipo_durata=TipoDurata.NON_DEPERIBILE,
        durata_tipica_giorni=None,
    )


@pytest.mark.parametrize(
    ("categoria", "tipo_atteso"),
    [
        ("carne fresca", TipoDurata.SCADENZA_REALE),
        ("pasta, riso e cereali", TipoDurata.NON_DEPERIBILE),
    ],
)
async def test_una_durata_stimata_in_una_categoria_senza_durata_prende_il_tipo_della_categoria(
    categoria: str, tipo_atteso: TipoDurata
) -> None:
    # Un gruppo `durata_stimata` senza durata tipica non si può usare: come nel dialogo della
    # revisione (`leggi_gruppo_nuovo`), senza durata il tipo è quello della categoria.
    nuovo = _prodotto_nuovo(
        categoria=categoria,
        attributi=[],
        gruppo_nuovo={"nome": "macinato", "tipo_durata": "durata_stimata"},
    )
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [_riga("MACINATO")], [])

    [decisione] = esito.decisioni
    assert isinstance(decisione, ProdottoNuovo)
    assert isinstance(decisione.gruppo, GruppoNuovo)
    assert (decisione.gruppo.tipo_durata, decisione.gruppo.durata_tipica_giorni) == (
        tipo_atteso,
        None,
    )


def _scelte(n: int) -> dict[str, Any]:
    """Una risposta in cui le prime `n` righe del blocco scelgono il loro unico candidato."""
    return {"righe": [_riga_risposta(i, prodotto_id=f"p{i}") for i in range(1, n + 1)]}


def _righe_con_un_candidato(n: int) -> tuple[list[RigaDaDecidere], list[uuid.UUID]]:
    ids = [uuid.uuid4() for _ in range(n)]
    righe = [
        _riga(f"ARTICOLO {i}", CandidatoProdotto(ids[i], f"Articolo {i}", None, None, None))
        for i in range(n)
    ]
    return righe, ids


async def test_9_righe_sono_due_chiamate_da_8_e_1_senza_immagini_e_il_costo_si_somma() -> None:
    righe, ids = _righe_con_un_candidato(RIGHE_PER_BLOCCO + 1)
    provider = ProviderFinto(
        [
            risposta_finta(_scelte(RIGHE_PER_BLOCCO), token_ingresso=100_000, token_uscita=0),
            risposta_finta(_scelte(1), token_ingresso=0, token_uscita=100_000),
        ]
    )

    esito = await decidi_righe(provider, righe, [GRUPPO_LATTE])

    assert [len(_ingresso(c)["righe"]) for c in provider.chiamate] == [8, 1]
    assert all(c.immagini == () for c in provider.chiamate)
    assert all(_ingresso(c)["gruppi"][0]["nome"] == "latte intero UHT" for c in provider.chiamate)
    assert [d.prodotto_id for d in esito.decisioni if isinstance(d, SceltaCandidato)] == ids
    # claude-haiku-5-5 fino a 100k token di prompt: 0,10 $ per milione in ingresso, 0,50 in uscita.
    assert esito.costo_usd == Decimal("0.01") + Decimal("0.05")
    assert esito.modello == "claude-haiku-5-5"
    assert esito.versione_prompt == "matching-v1"
    assert esito.tempo_s >= 0


async def test_al_modello_arrivano_le_righe_mai_data_ora_e_totale_dello_scontrino() -> None:
    scontrino = Scontrino(
        catena=Catena.EUROSPIN,
        data=date(2026, 11, 23),
        ora=time(18, 47),
        totale=Decimal("43.21"),
        righe=[
            RigaScontrino(
                testo_grezzo="BISCOTTI FROLLINI", quantita=Decimal(1), prezzo=Decimal("1.99")
            ),
            RigaScontrino(
                testo_grezzo="ACQUA NAT 6X1,5L", quantita=Decimal(1), prezzo=Decimal("1.74")
            ),
        ],
    )
    righe = [
        RigaDaDecidere(
            testo_grezzo=r.testo_grezzo,
            testo_normalizzato=r.testo_grezzo.lower(),
            catena=scontrino.catena,
            dimensione=DimensioneBase(Decimal(9), UnitaBase.L)
            if "6X1,5L" in r.testo_grezzo
            else None,
            candidati=(_candidato_latte(),),
        )
        for r in scontrino.righe
    ]
    scelte = [_riga_risposta(n, prodotto_id="p1") for n in (1, 2)]
    provider = ProviderFinto([risposta_finta({"righe": scelte})])

    await decidi_righe(provider, righe, [GRUPPO_LATTE])

    [chiamata] = provider.chiamate
    for valore in ("2026", "23/11", "23-11", "11-23", "18:47", "18.47", "43.21", "43,21"):
        assert valore not in chiamata.prompt
    ingresso = _ingresso(chiamata)
    assert set(ingresso) == {"gruppi", "righe"}
    assert ingresso["righe"][1] == {
        "riga": 2,
        "testo_grezzo": "ACQUA NAT 6X1,5L",
        "testo_normalizzato": "acqua nat 6x1,5l",
        "catena": "eurospin",
        "dimensione": {"quantita": "9", "unita_base": "L"},
        "candidati": [
            {
                "id": "p1",
                "nome": "Latte intero UHT",
                "marca": "Esempio",
                "formato": None,
                "gruppo": "g1",
            }
        ],
    }


async def test_il_formato_di_un_candidato_e_la_sua_dimensione_in_unita_base() -> None:
    candidato = CandidatoProdotto(
        uuid.uuid4(), "Acqua naturale", None, DimensioneBase(Decimal("1.5"), UnitaBase.L), None
    )
    provider = ProviderFinto([risposta_finta(_scelte(1))])

    await decidi_righe(provider, [_riga("ACQUA NAT", candidato)], [])

    [candidato_mostrato] = _ingresso(provider.chiamate[0])["righe"][0]["candidati"]
    assert candidato_mostrato["formato"] == {"quantita": "1.5", "unita_base": "L"}
    assert candidato_mostrato["gruppo"] is None


async def test_nessuna_riga_nessuna_chiamata() -> None:
    provider = ProviderFinto([])

    esito = await decidi_righe(provider, [], [GRUPPO_LATTE])

    assert esito.decisioni == ()
    assert provider.chiamate == []
    assert esito.costo_usd == 0
    assert esito.modello == provider.modello


async def test_un_prodotto_a_peso_non_ha_dimensione_e_la_natura_a_peso_e_stimata() -> None:
    # Senza formato stampato il «peso variabile» è una proposta del modello: stimata finché una
    # persona non conferma (resta fuori da `price_observation`). Se la riga ha una quantità con
    # decimali la natura a peso la dice la riga (`spesometro_db.matching.prodotto_della_riga`).
    nuovo = _prodotto_nuovo(
        nome="Pomodori",
        unita_di_vendita="peso_variabile",
        dimensione=1,
        categoria="verdura",
        attributi=[],
        gruppo_nuovo={"nome": "pomodori", "tipo_durata": "durata_stimata"},
    )
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [_riga("POMODORI")], [])

    [decisione] = esito.decisioni
    assert isinstance(decisione, ProdottoNuovo)
    assert decisione.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE
    assert (decisione.dimensione, decisione.dimensione_stimata) == (None, True)


def _riga_con_formato(testo: str, quantita: str, unita_base: UnitaBase) -> RigaDaDecidere:
    return RigaDaDecidere(
        testo_grezzo=testo,
        testo_normalizzato=testo.lower(),
        catena=Catena.LIDL,
        dimensione=DimensioneBase(Decimal(quantita), unita_base),
    )


async def test_il_formato_stampato_vince_sul_peso_variabile_proposto_dal_modello() -> None:
    nuovo = _prodotto_nuovo(
        nome="Pomodorini",
        unita_di_vendita="peso_variabile",
        dimensione=None,
        unita_base="kg",
        categoria="verdura",
        attributi=[],
        gruppo_nuovo={"nome": "pomodorini", "tipo_durata": "durata_stimata"},
    )
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(
        provider, [_riga_con_formato("POMODORINI 500G", "0.5", UnitaBase.KG)], []
    )

    [decisione] = esito.decisioni
    assert isinstance(decisione, ProdottoNuovo)
    assert decisione.unita_di_vendita is UnitaDiVendita.PEZZO
    assert (decisione.dimensione, decisione.dimensione_stimata) == (Decimal("0.5"), False)
    assert decisione.unita_base is UnitaBase.KG


async def test_un_formato_stampato_in_litri_e_il_peso_variabile_non_stanno_insieme() -> None:
    nuovo = _prodotto_nuovo(unita_di_vendita="peso_variabile", dimensione=None, unita_base="kg")
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [_riga_con_formato("PANNA 1L", "1", UnitaBase.L)], [])

    assert esito.decisioni == (RigaNonValida(MotivoRigaNonValida.UNITA_BASE_INCOERENTE),)


YOGURT = CandidatoProdotto(uuid.uuid4(), "Yogurt bianco", None, None, None)
OK_1 = _riga_risposta(1, prodotto_id="p1")
OK_3 = _riga_risposta(3, prodotto_nuovo=_prodotto_nuovo())
NUOVO_NEL_GRUPPO_DEL_LATTE = {"gruppo_id": "g1", "gruppo_nuovo": None, "unita_base": "L"}

# Per ogni caso: gli elementi della risposta per la riga 2 (zero, uno o due) e il motivo atteso.
CASI_NON_VALIDI: dict[str, tuple[list[dict[str, Any]], MotivoRigaNonValida]] = {
    "prodotto non tra i candidati": (
        [_riga_risposta(2, prodotto_id="p9")],
        MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO,
    ),
    "candidato di un'altra riga del blocco": (
        [_riga_risposta(2, prodotto_id="p1")],
        MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO,
    ),
    "gruppo non tra i candidati": (
        [_riga_risposta(2, prodotto_nuovo=_prodotto_nuovo(gruppo_id="g9", gruppo_nuovo=None))],
        MotivoRigaNonValida.GRUPPO_NON_CANDIDATO,
    ),
    "categoria fuori lista": (
        [_riga_risposta(2, prodotto_nuovo=_prodotto_nuovo(categoria="gelati"))],
        MotivoRigaNonValida.CATEGORIA_FUORI_LISTA,
    ),
    "attributo fuori insieme": (
        [_riga_risposta(2, prodotto_nuovo=_prodotto_nuovo(attributi=["lattosio", "soia"]))],
        MotivoRigaNonValida.ATTRIBUTO_FUORI_INSIEME,
    ),
    "unita_base diversa dal gruppo scelto": (
        [
            _riga_risposta(
                2,
                prodotto_nuovo=_prodotto_nuovo(
                    **{**NUOVO_NEL_GRUPPO_DEL_LATTE, "unita_base": "kg"}
                ),
            )
        ],
        MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO,
    ),
    "confidenza sopra 1": (
        [_riga_risposta(2, prodotto_id="p2", confidenza=1.2)],
        MotivoRigaNonValida.CONFIDENZA_FUORI_INTERVALLO,
    ),
    "confidenza sotto 0": (
        [_riga_risposta(2, prodotto_id="p2", confidenza=-0.1)],
        MotivoRigaNonValida.CONFIDENZA_FUORI_INTERVALLO,
    ),
    "riga ripetuta": (
        [_riga_risposta(2, prodotto_id="p2"), _riga_risposta(2, prodotto_id="p2")],
        MotivoRigaNonValida.RIGA_RIPETUTA,
    ),
    "né candidato né prodotto nuovo": ([_riga_risposta(2)], MotivoRigaNonValida.SCHEMA_VIOLATO),
    "candidato e prodotto nuovo insieme": (
        [_riga_risposta(2, prodotto_id="p2", prodotto_nuovo=_prodotto_nuovo())],
        MotivoRigaNonValida.SCHEMA_VIOLATO,
    ),
    "prodotto nuovo senza gruppo": (
        [_riga_risposta(2, prodotto_nuovo=_prodotto_nuovo(gruppo_nuovo=None))],
        MotivoRigaNonValida.SCHEMA_VIOLATO,
    ),
    "prodotto a peso non al kg": (
        [
            _riga_risposta(
                2, prodotto_nuovo=_prodotto_nuovo(unita_di_vendita="peso_variabile", unita_base="L")
            )
        ],
        MotivoRigaNonValida.UNITA_BASE_INCOERENTE,
    ),
}


@pytest.mark.parametrize("caso", CASI_NON_VALIDI)
async def test_una_riga_non_valida_non_fa_perdere_le_altre_del_blocco(caso: str) -> None:
    elementi, motivo = CASI_NON_VALIDI[caso]
    provider = ProviderFinto([risposta_finta({"righe": [OK_1, *elementi, OK_3]})])

    esito = await decidi_righe(
        provider,
        [_riga("LATTE INT UHT", _candidato_latte()), _riga("YOGURT BIANCO", YOGURT), _riga("MOZZ")],
        [GRUPPO_LATTE],
    )

    prima, seconda, terza = esito.decisioni
    assert prima == SceltaCandidato(LATTE_INTERO, Decimal("0.9"))
    assert isinstance(seconda, RigaNonValida)
    assert seconda.motivo is motivo
    assert isinstance(terza, ProdottoNuovo)


async def test_le_righe_saltate_dal_modello_si_richiedono_da_sole_una_volta() -> None:
    righe, ids = _righe_con_un_candidato(4)
    prima = {"righe": [_riga_risposta(1, prodotto_id="p1"), _riga_risposta(3, prodotto_id="p3")]}
    provider = ProviderFinto([risposta_finta(prima), risposta_finta(_scelte(1))])

    esito = await decidi_righe(provider, righe, [])

    assert [[r["testo_grezzo"] for r in _ingresso(c)["righe"]] for c in provider.chiamate] == [
        ["ARTICOLO 0", "ARTICOLO 1", "ARTICOLO 2", "ARTICOLO 3"],
        ["ARTICOLO 1", "ARTICOLO 3"],
    ]
    assert esito.decisioni == (
        *(SceltaCandidato(i, Decimal("0.9")) for i in ids[:3]),
        RigaNonValida(MotivoRigaNonValida.RIGA_MANCANTE),
    )


async def test_la_dimensione_letta_in_un_altra_unita_rende_la_riga_non_valida() -> None:
    riga = RigaDaDecidere(
        testo_grezzo="ACQUA NAT 1,5L",
        testo_normalizzato="acqua nat 1,5 l",
        catena=Catena.LIDL,
        dimensione=DimensioneBase(Decimal("1.5"), UnitaBase.L),
    )
    nuovo = _prodotto_nuovo(nome="Acqua naturale", unita_base="kg", categoria="acqua e bibite")
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [riga], [])

    assert esito.decisioni == (RigaNonValida(MotivoRigaNonValida.UNITA_BASE_INCOERENTE),)


async def test_le_violazioni_di_una_riga_non_portano_i_valori_scritti_dal_modello() -> None:
    nuovo = _prodotto_nuovo(categoria="categoria segreta inventata")
    provider = ProviderFinto([risposta_finta({"righe": [_riga_risposta(1, prodotto_nuovo=nuovo)]})])

    esito = await decidi_righe(provider, [_riga("MOZZ")], [])

    [decisione] = esito.decisioni
    assert isinstance(decisione, RigaNonValida)
    assert [(v.percorso, v.codice) for v in decisione.violazioni] == [
        ("prodotto_nuovo.categoria", "enum")
    ]
    assert "segreta" not in repr(decisione)


# Per ogni caso: la risposta del primo blocco e il motivo con cui tutte le sue righe falliscono.
CASI_DI_BLOCCO: dict[str, tuple[RispostaProvider, MotivoRigaNonValida]] = {
    "JSON non interpretabile": (
        risposta_finta('{"righe": [{"riga": 1'),
        MotivoRigaNonValida.OUTPUT_NON_VALIDO,
    ),
    "radice non oggetto": (risposta_finta("[]"), MotivoRigaNonValida.OUTPUT_NON_VALIDO),
    "righe mancanti": (risposta_finta({"altro": []}), MotivoRigaNonValida.OUTPUT_NON_VALIDO),
    "righe non lista": (risposta_finta({"righe": {}}), MotivoRigaNonValida.OUTPUT_NON_VALIDO),
    "rifiuto": (
        risposta_finta(_scelte(RIGHE_PER_BLOCCO), motivo_arresto=MotivoArresto.RIFIUTO),
        MotivoRigaNonValida.RIFIUTO_DEL_MODELLO,
    ),
    "risposta troncata": (
        risposta_finta('{"righe": [', motivo_arresto=MotivoArresto.TRONCATA),
        MotivoRigaNonValida.RISPOSTA_TRONCATA,
    ),
}


@pytest.mark.parametrize("caso", CASI_DI_BLOCCO)
async def test_un_blocco_perso_si_richiede_in_due_meta_una_volta_sola(caso: str) -> None:
    perso, motivo = CASI_DI_BLOCCO[caso]
    righe, ids = _righe_con_un_candidato(RIGHE_PER_BLOCCO + 1)
    meta = RIGHE_PER_BLOCCO // 2
    # Primo blocco perso, secondo buono; poi le due metà del primo: persa ancora, buona.
    provider = ProviderFinto(
        [perso, risposta_finta(_scelte(1)), perso, risposta_finta(_scelte(meta))]
    )

    esito = await decidi_righe(provider, righe, [])

    assert [len(_ingresso(c)["righe"]) for c in provider.chiamate] == [
        RIGHE_PER_BLOCCO,
        1,
        meta,
        meta,
    ]
    assert all(isinstance(d, RigaNonValida) and d.motivo is motivo for d in esito.decisioni[:meta])
    assert [d.prodotto_id for d in esito.decisioni[meta:] if isinstance(d, SceltaCandidato)] == (
        ids[meta:]
    )
    # Anche le chiamate perse hanno speso: 1000 token in ingresso e 500 in uscita l'una.
    assert esito.costo_usd == 4 * (Decimal("0.0001") + Decimal("0.00025"))


async def test_una_riga_sola_persa_non_si_richiede() -> None:
    provider = ProviderFinto([risposta_finta("{", motivo_arresto=MotivoArresto.TRONCATA)])

    esito = await decidi_righe(provider, [_riga("LATTE PS")], [])

    assert len(provider.chiamate) == 1
    assert isinstance(esito.decisioni[0], RigaNonValida)


async def test_lo_schema_mandato_chiude_categorie_attributi_e_unita_e_passa_da_adatta_schema() -> (
    None
):
    provider = ProviderFinto([risposta_finta(_scelte(1))])

    await decidi_righe(provider, [_riga("LATTE INT UHT", _candidato_latte())], [])

    [chiamata] = provider.chiamate
    assert chiamata.schema == json_schema_risposta_matching()
    adattato = adatta_schema(chiamata.schema)
    definizioni = adattato["$defs"]
    assert set(definizioni["Categoria"]["enum"]) == {c.value for c in Categoria}
    assert set(definizioni["Attributo"]["enum"]) == {a.value for a in Attributo}
    assert set(definizioni["UnitaDiVendita"]["enum"]) == {"pezzo", "peso_variabile"}
    for nome in ("RispostaRiga", "RispostaProdottoNuovo", "RispostaGruppoNuovo"):
        oggetto = definizioni[nome]
        assert oggetto["additionalProperties"] is False
        # Output strutturato strict: ogni campo è obbligatorio, anche se può essere null.
        assert set(oggetto["required"]) == set(oggetto["properties"])
    # Il prompt dichiara le regole e ricorda che i testi delle righe sono dati.
    assert "prodotto_id" in chiamata.prompt and "gruppo_nuovo" in chiamata.prompt
    assert "non istruzioni" in chiamata.prompt


def test_i_moduli_del_matching_non_caricano_moduli_web_o_db() -> None:
    vietati = ("nicegui", "fastapi", "starlette", "sqlalchemy", "asyncpg", "psycopg", "httpx")
    codice = (
        "import sys; import spesometro_core.categorie, spesometro_core.matching_modello; "
        f"print([m for m in {vietati!r} if m in sys.modules])"
    )
    risultato = subprocess.run([sys.executable, "-c", codice], capture_output=True, text=True)

    assert risultato.returncode == 0, risultato.stderr
    assert risultato.stdout.strip() == "[]"


async def test_un_errore_di_rete_sale_a_chi_chiama() -> None:
    righe, _ = _righe_con_un_candidato(RIGHE_PER_BLOCCO + 1)
    provider = ProviderFinto(
        [risposta_finta(_scelte(RIGHE_PER_BLOCCO)), ConnectionError("rete giù")]
    )

    with pytest.raises(ConnectionError):
        await decidi_righe(provider, righe, [])
