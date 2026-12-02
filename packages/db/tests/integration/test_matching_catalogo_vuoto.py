"""Matching a catalogo vuoto: `abbina_scontrino` su Postgres con `pg_trgm` e `ProviderFinto`.

Ticket 08: i passi «non prodotto» e «prodotto nuovo». Gli scontrini sono sintetici (le righe di
`packages/core/tests/sintetici`, più qualche riga inventata qui): mai righe reali (ADR 0011).
Le righe da decidere vanno al modello in ordine di testo grezzo: le risposte programmate
seguono quell'ordine.
"""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.decisione_matching import Passo
from spesometro_core.matching_modello import VERSIONE_PROMPT_MATCHING, MotivoRigaNonValida
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, abbina_scontrino
from spesometro_db.models import Receipt, ReceiptLine
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

# Le righe di `con_sconto.json`, sintetico.
CON_SCONTO = [
    ("LATTE PS UHT 1L", "2"),
    ("BANANE", "1.250"),
    ("PASTA SPAGHETTI 500G", "3"),
    ("VUOTO A RENDERE", "1"),
    ("YOGURT BIANCO 2X125G", "1"),
]


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def _scontrino(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    righe: list[tuple[str, str]],
    *,
    catena: str = "lidl",
    ora: int = 9,
) -> uuid.UUID:
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena=catena,
                data_ora=datetime(2026, 11, 2, ora, 12),
                totale=Decimal("10.09"),
            )
        )
        await session.execute(
            insert(ReceiptLine),
            [
                {
                    "user_id": user_id,
                    "receipt_id": receipt_id,
                    "testo_grezzo": testo,
                    "quantita": Decimal(quantita),
                    "prezzo": Decimal("1.00"),
                    "fonte": Fonte.SCONTRINO.value,
                    "fonte_id": receipt_id,
                }
                for testo, quantita in righe
            ],
        )
    return receipt_id


def _nuovo(
    riga: int,
    nome: str,
    *,
    unita_base: str,
    categoria: str,
    gruppo: str,
    unita_di_vendita: str = "pezzo",
    dimensione: float | None = None,
    tipo_durata: str = "durata_stimata",
    confidenza: float = 0.9,
) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": unita_di_vendita,
            "dimensione": dimensione,
            "unita_base": unita_base,
            "categoria": categoria,
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": gruppo, "tipo_durata": tipo_durata},
        },
        "confidenza": confidenza,
    }


def _risposta(*righe: dict[str, Any], **opzioni: Any) -> Any:
    return risposta_finta({"righe": list(righe)}, **opzioni)


# Le quattro righe prodotto di `con_sconto`, in ordine di testo grezzo.
BANANE = _nuovo(
    1,
    "Banane",
    unita_base="kg",
    categoria="frutta",
    gruppo="banane",
    unita_di_vendita="peso_variabile",
)
LATTE = _nuovo(
    2,
    "Latte parzialmente scremato UHT",
    unita_base="L",
    categoria="latte e panna",
    gruppo="latte parzialmente scremato UHT",
    confidenza=0.95,
)
PASTA = _nuovo(
    3,
    "Spaghetti",
    unita_base="kg",
    categoria="pasta, riso e cereali",
    gruppo="pasta secca",
    tipo_durata="non_deperibile",
)
YOGURT = _nuovo(4, "Yogurt bianco", unita_base="kg", categoria="yogurt e dessert", gruppo="yogurt")


def _ingresso(provider: ProviderFinto) -> dict[str, Any]:
    """I dati mandati al modello nella prima chiamata: il JSON dopo `DATI:` del prompt."""
    return json.loads(provider.chiamate[0].prompt.rsplit("DATI:\n", 1)[1])


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _riga(fabbrica: Fabbrica, testo: str) -> RowMapping:
    (riga,) = await _righe(
        fabbrica, "SELECT * FROM receipt_line WHERE testo_grezzo = :testo", testo=testo
    )
    return riga


async def _prodotto_della_riga(fabbrica: Fabbrica, testo: str) -> RowMapping:
    (prodotto,) = await _righe(
        fabbrica,
        "SELECT p.* FROM product p JOIN receipt_line r ON r.product_id = p.id"
        " WHERE r.testo_grezzo = :testo",
        testo=testo,
    )
    return prodotto


async def _conteggi(fabbrica: Fabbrica) -> tuple[int, int, int]:
    (riga,) = await _righe(
        fabbrica,
        "SELECT (SELECT count(*) FROM product) AS prodotti,"
        " (SELECT count(*) FROM product_group) AS gruppi,"
        " (SELECT count(*) FROM product_alias) AS alias",
    )
    return riga["prodotti"], riga["gruppi"], riga["alias"]


async def _abbina(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> EsitoMatching:
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    return esito


async def test_a_catalogo_vuoto_ogni_riga_prodotto_porta_a_un_prodotto_auto_col_suo_gruppo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    provider = ProviderFinto([_risposta(BANANE, LATTE, PASTA, YOGURT)])

    await _abbina(fabbrica, provider, utente, receipt_id)

    for testo, _ in CON_SCONTO:
        if testo == "VUOTO A RENDERE":
            continue
        riga = await _riga(fabbrica, testo)
        assert riga["product_id"] is not None
        assert riga["non_prodotto"] is False
        # La provenienza della riga non cambia.
        assert (riga["fonte"], riga["fonte_id"], riga["stato"]) == ("scontrino", receipt_id, "auto")
        prodotto = await _prodotto_della_riga(fabbrica, testo)
        assert prodotto["user_id"] == utente
        assert prodotto["stato"] == "auto"
        assert prodotto["fonte"] == "scontrino"
        assert prodotto["fonte_id"] == receipt_id
        assert prodotto["attributi_verificati"] is False
        assert prodotto["group_id"] is not None
        (gruppo,) = await _righe(
            fabbrica, "SELECT * FROM product_group WHERE id = :id", id=prodotto["group_id"]
        )
        assert gruppo["user_id"] == utente
        # Story 32: gruppo e prodotto nella stessa `unita_base`, quantità convertibile.
        assert gruppo["unita_base"] == prodotto["unita_base"]
        assert prodotto["unita_di_vendita"] == "peso_variabile" or prodotto["dimensione_base"]
        (alias,) = await _righe(
            fabbrica, "SELECT * FROM product_alias WHERE testo_grezzo = :testo", testo=testo
        )
        assert alias["product_id"] == prodotto["id"]
        assert alias["stato"] == "auto"
        assert alias["catena"] == "lidl"
        assert alias["confidenza"] == prodotto["confidenza"]
        assert alias["testo_normalizzato"]

    latte = await _prodotto_della_riga(fabbrica, "LATTE PS UHT 1L")
    assert latte["confidenza"] == Decimal("0.950")
    (gruppo_latte,) = await _righe(
        fabbrica, "SELECT * FROM product_group WHERE id = :id", id=latte["group_id"]
    )
    assert gruppo_latte["nome"] == "latte parzialmente scremato UHT"
    assert gruppo_latte["categoria"] == "latte e panna"
    assert gruppo_latte["tipo_durata"] == "durata_stimata"
    assert gruppo_latte["durata_tipica_giorni"] == 7
    assert gruppo_latte["formato_riferimento"] == Decimal(1)


async def test_il_vuoto_a_rendere_e_non_prodotto_senza_prodotto(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    provider = ProviderFinto([_risposta(BANANE, LATTE, PASTA, YOGURT)])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    vuoto = await _riga(fabbrica, "VUOTO A RENDERE")
    assert vuoto["non_prodotto"] is True
    assert vuoto["product_id"] is None
    # Il modello non la vede.
    assert "VUOTO A RENDERE" not in provider.chiamate[0].prompt
    (riga_esito,) = [r for r in esito.righe if r.receipt_line_id == vuoto["id"]]
    assert riga_esito.passo is Passo.NON_PRODOTTO
    assert await _conteggi(fabbrica) == (4, 4, 4)


async def test_l_esito_riga_per_riga_dice_passo_prodotto_gruppo_e_confidenza(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    provider = ProviderFinto([_risposta(BANANE, LATTE, PASTA, YOGURT)])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert esito.modello == "claude-haiku-5-5"
    assert esito.versione_prompt == VERSIONE_PROMPT_MATCHING
    assert esito.costo_usd > 0
    assert len(esito.righe) == 5
    latte = await _prodotto_della_riga(fabbrica, "LATTE PS UHT 1L")
    riga_latte = await _riga(fabbrica, "LATTE PS UHT 1L")
    (riga_esito,) = [r for r in esito.righe if r.receipt_line_id == riga_latte["id"]]
    assert riga_esito.passo is Passo.MODELLO_NUOVO
    assert riga_esito.product_id == latte["id"]
    assert riga_esito.group_id == latte["group_id"]
    assert riga_esito.confidenza == Decimal("0.95")
    assert riga_esito.motivo is None
    assert riga_esito.miglior_candidato is None
    assert riga_esito.somiglianza is None


async def test_formato_stampato_non_stimato_formato_del_modello_stimato_riga_a_peso_in_kg(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(
        fabbrica,
        utente,
        [("MELE GOLDEN SFUSE", "1.250"), ("PASSATA POMODORO", "1"), ("PASTA SPAGHETTI 500G", "3")],
    )
    mele = _nuovo(1, "Mele golden", unita_base="kg", categoria="frutta", gruppo="mele")
    passata = _nuovo(
        2,
        "Passata di pomodoro",
        unita_base="kg",
        categoria="conserve e sughi",
        gruppo="passata di pomodoro",
        dimensione=0.7,
        tipo_durata="non_deperibile",
    )
    pasta = {**PASTA, "riga": 3}
    provider = ProviderFinto([_risposta(mele, passata, pasta)])

    await _abbina(fabbrica, provider, utente, receipt_id)

    stampato = await _prodotto_della_riga(fabbrica, "PASTA SPAGHETTI 500G")
    assert stampato["dimensione_stimata"] is False
    assert stampato["dimensione_base"] == Decimal("0.500")
    assert stampato["dimensione_originale_quantita"] == Decimal(500)
    assert stampato["dimensione_originale_unita"] == "g"
    stimato = await _prodotto_della_riga(fabbrica, "PASSATA POMODORO")
    assert stimato["dimensione_stimata"] is True
    assert stimato["dimensione_base"] == Decimal("0.7")
    # Riga a peso: la quantità con decimali decide, anche se il modello ha detto `pezzo`.
    a_peso = await _prodotto_della_riga(fabbrica, "MELE GOLDEN SFUSE")
    assert a_peso["unita_di_vendita"] == "peso_variabile"
    assert a_peso["unita_base"] == "kg"
    assert a_peso["dimensione_base"] is None
    assert a_peso["dimensione_stimata"] is False
    prodotti = await _righe(fabbrica, "SELECT attributi_verificati FROM product")
    assert {p["attributi_verificati"] for p in prodotti} == {False}


async def test_una_riga_a_quantita_intera_che_il_modello_vende_a_peso_e_in_kg_senza_dimensione(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, [("PETTO DI POLLO", "1")])
    pollo = _nuovo(
        1,
        "Petto di pollo",
        unita_base="kg",
        categoria="carne fresca",
        gruppo="petto di pollo",
        unita_di_vendita="peso_variabile",
        dimensione=0.4,
        tipo_durata="scadenza_reale",
    )
    provider = ProviderFinto([_risposta(pollo)])

    await _abbina(fabbrica, provider, utente, receipt_id)

    prodotto = await _prodotto_della_riga(fabbrica, "PETTO DI POLLO")
    assert prodotto["unita_di_vendita"] == "peso_variabile"
    assert prodotto["unita_base"] == "kg"
    assert prodotto["dimensione_base"] is None
    (gruppo,) = await _righe(fabbrica, "SELECT * FROM product_group")
    assert (gruppo["tipo_durata"], gruppo["durata_tipica_giorni"]) == ("scadenza_reale", None)


async def test_due_righe_identiche_portano_allo_stesso_prodotto_con_un_solo_alias(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(
        fabbrica, utente, [("LATTE PS UHT 1L", "1"), ("LATTE PS UHT 1L", "1")]
    )
    provider = ProviderFinto([_risposta({**LATTE, "riga": 1})])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    # Decisa una volta sola: al modello una riga.
    assert len(_ingresso(provider)["righe"]) == 1
    righe = await _righe(fabbrica, "SELECT product_id FROM receipt_line")
    assert len({r["product_id"] for r in righe}) == 1
    assert righe[0]["product_id"] is not None
    (alias,) = await _righe(fabbrica, "SELECT * FROM product_alias")
    assert alias["testo_normalizzato"] == "latte parzialmente scremato uht 1l"
    assert [r.passo for r in esito.righe] == [Passo.MODELLO_NUOVO, Passo.MODELLO_NUOVO]
    assert await _conteggi(fabbrica) == (1, 1, 1)


def _articoli(quanti: int) -> list[str]:
    return [f"ARTICOLO SINTETICO {n:02d}" for n in range(1, quanti + 1)]


def _articolo(riga: int, gruppo: str) -> dict[str, Any]:
    return _nuovo(riga, f"Articolo {riga}", unita_base="pezzo", categoria="altro", gruppo=gruppo)


async def test_gruppi_nuovi_con_lo_stesso_nome_in_blocchi_diversi_sono_un_gruppo_solo(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # 16 righe diverse: due blocchi (15 + 1).
    testi = _articoli(16)
    receipt_id = await _scontrino(fabbrica, utente, [(t, "1") for t in testi])
    primo = [_articolo(n, f"gruppo {n}") for n in range(1, 16)]
    primo[0] = _articolo(1, "Pasta secca")
    primo[1] = _articolo(2, "pasta   SECCA ")
    provider = ProviderFinto([_risposta(*primo), _risposta(_articolo(1, "PASTA SECCA"))])

    await _abbina(fabbrica, provider, utente, receipt_id)

    assert len(provider.chiamate) == 2
    gruppi = {
        (await _prodotto_della_riga(fabbrica, testo))["group_id"]
        for testo in (testi[0], testi[1], testi[15])
    }
    assert len(gruppi) == 1
    assert await _conteggi(fabbrica) == (16, 14, 16)


async def test_un_gruppo_nuovo_uguale_con_altra_unita_base_lascia_la_riga_da_abbinare(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    testi = _articoli(2)
    receipt_id = await _scontrino(fabbrica, utente, [(t, "1") for t in testi])
    in_kg = {**_articolo(2, "Pasta secca")}
    in_kg["prodotto_nuovo"] = {**in_kg["prodotto_nuovo"], "unita_base": "kg"}
    provider = ProviderFinto([_risposta(_articolo(1, "pasta secca"), in_kg)])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert [r.motivo for r in esito.righe] == [
        None,
        MotivoRigaNonValida.UNITA_BASE_DIVERSA_DAL_GRUPPO,
    ]
    assert await _conteggi(fabbrica) == (1, 1, 1)


async def test_una_riga_non_valida_nella_risposta_resta_da_abbinare_e_le_altre_no(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    fuori_lista = {**LATTE, "prodotto_nuovo": {**LATTE["prodotto_nuovo"], "categoria": "gelati"}}
    provider = ProviderFinto([_risposta(BANANE, fuori_lista, PASTA, YOGURT)])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    latte = await _riga(fabbrica, "LATTE PS UHT 1L")
    assert latte["product_id"] is None
    assert latte["non_prodotto"] is False
    (riga_esito,) = [r for r in esito.righe if r.receipt_line_id == latte["id"]]
    assert riga_esito.passo is None
    assert riga_esito.motivo is MotivoRigaNonValida.CATEGORIA_FUORI_LISTA
    for testo in ("BANANE", "PASTA SPAGHETTI 500G", "YOGURT BIANCO 2X125G"):
        assert (await _riga(fabbrica, testo))["product_id"] is not None
    assert await _conteggi(fabbrica) == (3, 3, 3)


@pytest.mark.parametrize(
    ("primo_blocco", "motivo"),
    [
        (risposta_finta('{"righe": [{"riga": 1,'), MotivoRigaNonValida.OUTPUT_NON_VALIDO),
        (
            risposta_finta({"righe": []}, motivo_arresto=MotivoArresto.RIFIUTO),
            MotivoRigaNonValida.RIFIUTO_DEL_MODELLO,
        ),
        (
            risposta_finta({"righe": []}, motivo_arresto=MotivoArresto.TRONCATA),
            MotivoRigaNonValida.RISPOSTA_TRONCATA,
        ),
    ],
)
async def test_un_blocco_non_valido_lascia_da_abbinare_le_sue_righe_e_gli_altri_proseguono(
    fabbrica: Fabbrica, utente: uuid.UUID, primo_blocco: Any, motivo: MotivoRigaNonValida
) -> None:
    testi = _articoli(16)
    receipt_id = await _scontrino(fabbrica, utente, [(t, "1") for t in testi])
    provider = ProviderFinto([primo_blocco, _risposta(_articolo(1, "altro"))])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    righe = {r["testo_grezzo"]: r for r in await _righe(fabbrica, "SELECT * FROM receipt_line")}
    assert all(righe[t]["product_id"] is None for t in testi[:15])
    assert righe[testi[15]]["product_id"] is not None
    assert [r.motivo for r in esito.righe] == [motivo] * 15 + [None]
    assert await _conteggi(fabbrica) == (1, 1, 1)


async def test_un_errore_del_servizio_sale_senza_scrivere_nulla(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    provider = ProviderFinto([ConnectionError("rete giù")])

    with pytest.raises(ConnectionError):
        await abbina_scontrino(fabbrica, provider, user_id=utente, receipt_id=receipt_id)

    assert await _conteggi(fabbrica) == (0, 0, 0)
    assert (await _riga(fabbrica, "VUOTO A RENDERE"))["non_prodotto"] is False


async def test_al_modello_solo_le_righe_senza_data_ora_totale_ne_immagini(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    provider = ProviderFinto([_risposta(BANANE, LATTE, PASTA, YOGURT)])

    await _abbina(fabbrica, provider, utente, receipt_id)

    (chiamata,) = provider.chiamate
    assert chiamata.immagini == ()
    for vietato in ("2026", "11-02", "02/11", "09:12", "9:12", "10.09", "10,09", str(receipt_id)):
        assert vietato not in chiamata.prompt
    righe = _ingresso(provider)["righe"]
    assert [r["testo_grezzo"] for r in righe] == [
        "BANANE",
        "LATTE PS UHT 1L",
        "PASTA SPAGHETTI 500G",
        "YOGURT BIANCO 2X125G",
    ]
    assert set(righe[0]) == {
        "riga",
        "testo_grezzo",
        "testo_normalizzato",
        "catena",
        "dimensione",
        "candidati",
    }


async def test_rieseguire_non_crea_nulla_e_senza_righe_da_abbinare_non_chiama_il_modello(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    primo = ProviderFinto([_risposta(BANANE, LATTE, PASTA, YOGURT)])
    await _abbina(fabbrica, primo, utente, receipt_id)
    query = "SELECT id, product_id, non_prodotto FROM receipt_line ORDER BY id"
    prima = await _righe(fabbrica, query)
    provider = ProviderFinto([])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert provider.chiamate == []
    assert esito.righe == ()
    assert esito.costo_usd == 0
    assert await _conteggi(fabbrica) == (4, 4, 4)
    assert await _righe(fabbrica, query) == prima


async def test_rieseguire_dopo_una_riga_non_valida_decide_solo_quella(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    senza_confidenza = {k: v for k, v in LATTE.items() if k != "confidenza"}
    primo = ProviderFinto([_risposta(BANANE, senza_confidenza, PASTA, YOGURT)])
    await _abbina(fabbrica, primo, utente, receipt_id)
    provider = ProviderFinto([_risposta({**LATTE, "riga": 1})])

    esito = await _abbina(fabbrica, provider, utente, receipt_id)

    assert [r["testo_grezzo"] for r in _ingresso(provider)["righe"]] == ["LATTE PS UHT 1L"]
    assert [r.passo for r in esito.righe] == [Passo.MODELLO_NUOVO]
    assert await _conteggi(fabbrica) == (4, 4, 4)


async def test_il_receipt_di_un_altro_utente_non_si_legge_ne_si_scrive(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    receipt_id = await _scontrino(fabbrica, utente, CON_SCONTO)
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    provider = ProviderFinto([])

    esito = await abbina_scontrino(fabbrica, provider, user_id=altro, receipt_id=receipt_id)

    assert esito is None
    assert provider.chiamate == []
    assert await _conteggi(fabbrica) == (0, 0, 0)
    assert (await _riga(fabbrica, "VUOTO A RENDERE"))["non_prodotto"] is False


async def test_un_secondo_scontrino_con_la_stessa_riga_non_fallisce_sull_alias(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    """Senza il passo «alias esatto» (ticket 09) la stessa riga torna al modello: l'alias già
    presente resta quello e lo scontrino si abbina lo stesso. Il ticket 09 sostituisce questo
    caso con l'abbinamento per alias, senza modello."""
    primo = await _scontrino(fabbrica, utente, [("LATTE PS UHT 1L", "1")])
    secondo = await _scontrino(fabbrica, utente, [("LATTE PS UHT 1L", "1")], ora=18)
    latte = {**LATTE, "riga": 1}
    await _abbina(fabbrica, ProviderFinto([_risposta(latte)]), utente, primo)

    await _abbina(fabbrica, ProviderFinto([_risposta(latte)]), utente, secondo)

    righe = await _righe(fabbrica, "SELECT product_id FROM receipt_line")
    assert all(r["product_id"] is not None for r in righe)
    (alias,) = await _righe(fabbrica, "SELECT * FROM product_alias")
    assert alias["fonte_id"] == primo
