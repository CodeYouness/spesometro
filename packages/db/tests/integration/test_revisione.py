"""Coda di revisione: elenco di ciò che è `auto`, conteggio e conferma (ticket 13); cambia
prodotto (ticket 14); cambia gruppo e gruppo nuovo (ticket 15); correggi (ticket 16); rifiuta
(ticket 17); righe messe da parte ed «È un prodotto».

Postgres usa e getta; il catalogo si prepara inserendo direttamente prodotti, gruppi e alias
come li scrive il matching (`stato` `auto`). Dati sintetici.
"""

import itertools
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Catena, TipoDurata
from spesometro_core.categorie import Categoria
from spesometro_core.decisione_matching import Passo
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_core.matching_modello import GruppoNuovo
from spesometro_core.provider.finto import ProviderFinto
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.catalogo import candidati_simili, scontrino_da_abbinare
from spesometro_db.guardrail import ControlloSpesa
from spesometro_db.matching import abbina_scontrino
from spesometro_db.models import Job, Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_db.revisione import (
    AbbinamentoInRevisione,
    CampiCorrezione,
    CampoNonValido,
    Correzione,
    ProdottoInRevisione,
    RigaMessaDaParte,
    cambia_gruppo,
    cambia_prodotto,
    cerca_prodotti,
    conferma_abbinamento,
    conferma_formato,
    conferma_prodotto,
    conta_elementi_in_revisione,
    correggi_prodotto,
    elementi_in_revisione,
    leggi_correzione,
    prodotti_da_completare,
    rifiuta_abbinamento,
    righe_messe_da_parte,
    segna_come_prodotto,
    sposta_in_gruppo_nuovo,
)
from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# Le correzioni qui non arrivano ai tetti: quelli li prova `test_riprova_offerte`.
CONTROLLO = ControlloSpesa(LIMITI_DEFAULT, datetime(2026, 11, 25, 12, 0, tzinfo=UTC))

type Fabbrica = async_sessionmaker[AsyncSession]

# Un orario diverso per ogni scontrino: la chiave naturale del `Receipt` è unica.
_MINUTI = itertools.count()


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def _gruppo(fabbrica: Fabbrica, user_id: uuid.UUID, *, unita_base: str = "L") -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome="latte",
                categoria="latte e panna",
                unita_base=unita_base,
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
            .returning(ProductGroup.id)
        )


async def _prodotto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    nome: str = "Latte UHT",
    stato: str = "auto",
    confidenza: str | None = "0.900",
    dimensione_stimata: bool = False,
    in_uso: bool = True,
    **altri: Any,
) -> uuid.UUID:
    """Un `Product` come lo scrive il matching. `in_uso`: con un alias `rivisto` di un'altra
    catena e di un testo suo, che non entra in coda: un prodotto `auto` senza righe né alias non
    rifiutati non è in revisione né candidato per nome (`catalogo.prodotto_in_uso`)."""
    valori = {
        "user_id": user_id,
        "nome": nome,
        "group_id": group_id,
        "unita_di_vendita": "pezzo",
        "dimensione_originale_quantita": Decimal("1"),
        "dimensione_originale_unita": "L",
        "dimensione_base": Decimal("1"),
        "unita_base": "L",
        "fonte": "scontrino",
        "stato": stato,
        "confidenza": None if confidenza is None else Decimal(confidenza),
        "dimensione_stimata": dimensione_stimata,
        **altri,
    }
    async with fabbrica() as session, session.begin():
        product_id = await session.scalar(insert(Product).values(**valori).returning(Product.id))
    if in_uso:
        testo = f"IN USO {product_id}"
        await _alias(fabbrica, user_id, product_id, testo=testo, stato="rivisto", catena="altra")
    return product_id


async def _alias(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    product_id: uuid.UUID,
    *,
    testo: str = "LATTE UHT 1L",
    stato: str = "auto",
    confidenza: str | None = "0.900",
    catena: str = "lidl",
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductAlias)
            .values(
                user_id=user_id,
                testo_grezzo=testo,
                testo_normalizzato=testo.lower(),
                catena=catena,
                product_id=product_id,
                fonte="scontrino",
                stato=stato,
                confidenza=None if confidenza is None else Decimal(confidenza),
            )
            .returning(ProductAlias.id)
        )


async def _elenco(fabbrica: Fabbrica, user_id: uuid.UUID) -> list[Any]:
    async with fabbrica() as session:
        return list(await elementi_in_revisione(session, user_id=user_id))


async def test_l_elenco_ha_alias_e_prodotti_auto_dell_utente_a_confidenza_crescente(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo, nome="Latte UHT", confidenza="0.700")
    panna = await _prodotto(fabbrica, io, gruppo, nome="Panna", confidenza="0.950")
    alias_latte = await _alias(fabbrica, io, latte, testo="LATTE UHT 1L", confidenza="0.800")
    alias_panna = await _alias(fabbrica, io, panna, testo="PANNA 200ML", confidenza="0.400")
    # Fuori dall'elenco: rivisti, rifiutati, dell'altro utente.
    rivisto = await _prodotto(fabbrica, io, gruppo, nome="Rivisto", stato="rivisto")
    await _alias(fabbrica, io, rivisto, testo="RIVISTO", stato="rivisto")
    await _alias(fabbrica, io, latte, testo="PANNA 200ML", stato="rifiutato", confidenza="0.1")
    await _prodotto(fabbrica, io, gruppo, nome="Rifiutato", stato="rifiutato")
    gruppo_altro = await _gruppo(fabbrica, altro)
    suo = await _prodotto(fabbrica, altro, gruppo_altro, nome="Suo", confidenza="0.010")
    await _alias(fabbrica, altro, suo, testo="SUO", confidenza="0.010")

    elenco = await _elenco(fabbrica, io)

    assert [(type(e), e.id) for e in elenco] == [
        (AbbinamentoInRevisione, alias_panna),
        (ProdottoInRevisione, latte),
        (AbbinamentoInRevisione, alias_latte),
        (ProdottoInRevisione, panna),
    ]
    assert [e.confidenza for e in elenco] == [
        Decimal("0.400"),
        Decimal("0.700"),
        Decimal("0.800"),
        Decimal("0.950"),
    ]
    abbinamento = elenco[0]
    assert (abbinamento.testo_grezzo, abbinamento.catena, abbinamento.product_id) == (
        "PANNA 200ML",
        "lidl",
        panna,
    )
    assert abbinamento.nome_prodotto == "Panna"
    assert elenco[1].nome == "Latte UHT"
    assert elenco[1].nome_gruppo == "latte"


async def _riga(fabbrica: Fabbrica, user_id: uuid.UUID, product_id: uuid.UUID) -> None:
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 9, 12),
                totale=Decimal("5.34"),
            )
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo="LATTE UHT",
                quantita=Decimal("1"),
                prezzo=Decimal("5.34"),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )


async def _stato_alias(fabbrica: Fabbrica, alias_id: uuid.UUID) -> tuple[str, Decimal | None]:
    async with fabbrica() as session:
        riga = (
            await session.execute(
                select(ProductAlias.stato, ProductAlias.confidenza).where(
                    ProductAlias.id == alias_id
                )
            )
        ).one()
    return riga.stato, riga.confidenza


async def test_la_conferma_di_un_abbinamento_porta_l_alias_a_rivisto(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    latte = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    alias = await _alias(fabbrica, io, latte, confidenza="0.600")

    async with fabbrica() as session, session.begin():
        assert await conferma_abbinamento(session, user_id=io, alias_id=alias) is True

    # Solo lo stato: la confidenza resta quella del matching (il passo alias dà 1 ai rivisti).
    assert await _stato_alias(fabbrica, alias) == ("rivisto", Decimal("0.600"))
    assert alias not in [e.id for e in await _elenco(fabbrica, io)]


async def _prodotto_letto(fabbrica: Fabbrica, product_id: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(
                select(
                    Product.stato,
                    Product.dimensione_stimata,
                    Product.attributi_verificati,
                    Product.attributi,
                ).where(Product.id == product_id)
            )
        ).one()


async def _prezzi_da_scontrino(fabbrica: Fabbrica, product_id: uuid.UUID) -> list[Decimal]:
    async with fabbrica() as session:
        return list(
            await session.scalars(
                text(
                    "SELECT prezzo_unitario FROM price_observation"
                    " WHERE product_id = :p AND fonte = 'scontrino'"
                ),
                {"p": product_id},
            )
        )


async def test_la_conferma_di_un_prodotto_stimato_rende_affidabile_il_formato_non_gli_attributi(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    latte = await _prodotto(
        fabbrica,
        io,
        await _gruppo(fabbrica, io),
        dimensione_stimata=True,
        attributi=["lattosio"],
    )
    await _riga(fabbrica, io, latte)
    assert await _prezzi_da_scontrino(fabbrica, latte) == []

    async with fabbrica() as session, session.begin():
        assert await conferma_prodotto(session, user_id=io, product_id=latte) is True

    letto = await _prodotto_letto(fabbrica, latte)
    assert (letto.stato, letto.dimensione_stimata) == ("rivisto", False)
    # La conferma non vale per gli attributi (ADR 0021, punto 10): restano da verificare.
    assert (letto.attributi_verificati, letto.attributi) == (False, ["lattosio"])
    assert await _prezzi_da_scontrino(fabbrica, latte) == [Decimal("5.3400")]
    assert latte not in [e.id for e in await _elenco(fabbrica, io)]


async def _conta(fabbrica: Fabbrica, user_id: uuid.UUID) -> int:
    async with fabbrica() as session:
        return await conta_elementi_in_revisione(session, user_id=user_id)


async def test_il_conteggio_scende_di_uno_a_ogni_conferma(fabbrica: Fabbrica) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo)
    alias = await _alias(fabbrica, io, latte)
    rivisto = await _prodotto(fabbrica, io, gruppo, nome="Rivisto", stato="rivisto")
    await _alias(fabbrica, io, rivisto, testo="RIVISTO", stato="rivisto")
    await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro))
    assert await _conta(fabbrica, io) == 2

    async with fabbrica() as session, session.begin():
        await conferma_abbinamento(session, user_id=io, alias_id=alias)
    assert await _conta(fabbrica, io) == 1

    async with fabbrica() as session, session.begin():
        await conferma_prodotto(session, user_id=io, product_id=latte)
    assert await _conta(fabbrica, io) == 0
    assert await _conta(fabbrica, altro) == 1


async def test_la_conferma_su_un_elemento_di_un_altro_utente_non_scrive_nulla(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    suo = await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), dimensione_stimata=True)
    suo_alias = await _alias(fabbrica, altro, suo)

    async with fabbrica() as session, session.begin():
        assert await conferma_abbinamento(session, user_id=io, alias_id=suo_alias) is False
        assert await conferma_prodotto(session, user_id=io, product_id=suo) is False

    assert (await _stato_alias(fabbrica, suo_alias))[0] == "auto"
    letto = await _prodotto_letto(fabbrica, suo)
    assert (letto.stato, letto.dimensione_stimata) == ("auto", True)
    assert await _conta(fabbrica, altro) == 2


async def test_i_prodotti_confermati_con_attributi_non_verificati_restano_da_verificare(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo, nome="Latte", attributi=["lattosio"])
    await _prodotto(fabbrica, io, gruppo, nome="Auto")  # ancora in coda: non qui
    verificato = await _prodotto(
        fabbrica, io, gruppo, nome="Verificato", stato="rivisto", attributi_verificati=True
    )
    await _prodotto(fabbrica, io, gruppo, nome="Rifiutato", stato="rifiutato")
    await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), stato="rivisto")

    async with fabbrica() as session, session.begin():
        await conferma_prodotto(session, user_id=io, product_id=latte)
    async with fabbrica() as session:
        da_verificare = await prodotti_da_completare(session, user_id=io)

    assert [(p.id, p.stato, p.attributi) for p in da_verificare] == [
        (latte, "rivisto", ("lattosio",))
    ]
    assert verificato not in [p.id for p in da_verificare]
    # Non sono elementi in revisione: il conteggio della home non li conta.
    assert await _conta(fabbrica, io) == 1


# Cambia prodotto (ticket 14).


async def _riga_di(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    *,
    testo: str = "LATTE UHT 1L",
    catena: str = "lidl",
    product_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Una riga in uno scontrino suo, abbinata a `product_id` (o da abbinare)."""
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena=catena,
                data_ora=datetime(2026, 11, 2, 9) + timedelta(minutes=next(_MINUTI)),
                totale=Decimal("1.50"),
            )
        )
        return await session.scalar(
            insert(ReceiptLine)
            .values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo,
                quantita=Decimal("1"),
                prezzo=Decimal("1.50"),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
            .returning(ReceiptLine.id)
        )


async def _prodotto_della_riga(fabbrica: Fabbrica, riga: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(
                select(
                    ReceiptLine.product_id,
                    ReceiptLine.non_prodotto,
                    ReceiptLine.stato,
                    ReceiptLine.fonte,
                ).where(ReceiptLine.id == riga)
            )
        ).one()


async def _alias_validi(fabbrica: Fabbrica, user_id: uuid.UUID, testo: str) -> list[Any]:
    """Gli alias non rifiutati dell'utente per il testo (catena Lidl)."""
    async with fabbrica() as session:
        return list(
            (
                await session.execute(
                    select(ProductAlias).where(
                        ProductAlias.user_id == user_id,
                        ProductAlias.catena == "lidl",
                        ProductAlias.testo_grezzo == testo,
                        ProductAlias.stato != "rifiutato",
                    )
                )
            ).scalars()
        )


async def test_cambiare_prodotto_rifiuta_l_alias_e_sposta_le_righe_di_quella_catena(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    sbagliato = await _prodotto(fabbrica, io, gruppo, nome="Latte UHT")
    giusto = await _prodotto(fabbrica, io, gruppo, nome="Latte intero", stato="rivisto")
    alias = await _alias(fabbrica, io, sbagliato, testo="LATTE UHT 1L")
    righe = [await _riga_di(fabbrica, io, product_id=sbagliato) for _ in range(2)]
    eurospin = await _riga_di(fabbrica, io, catena="eurospin", product_id=sbagliato)

    async with fabbrica() as session, session.begin():
        assert await cambia_prodotto(session, user_id=io, alias_id=alias, product_id=giusto) is True

    assert (await _stato_alias(fabbrica, alias))[0] == "rifiutato"
    (nuovo,) = await _alias_validi(fabbrica, io, "LATTE UHT 1L")
    assert (nuovo.product_id, nuovo.stato, nuovo.fonte) == (giusto, "rivisto", "umano")
    assert nuovo.testo_normalizzato == "latte uht 1l"
    for riga in righe:
        letta = await _prodotto_della_riga(fabbrica, riga)
        # Le righe passano al prodotto giusto e restano con la loro provenienza.
        assert (letta.product_id, letta.stato, letta.fonte) == (giusto, "auto", "scontrino")
    assert (await _prodotto_della_riga(fabbrica, eurospin)).product_id == sbagliato
    assert alias not in [e.id for e in await _elenco(fabbrica, io)]


async def test_dopo_il_cambio_una_riga_futura_uguale_va_al_prodotto_scelto_con_confidenza_1(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    sbagliato = await _prodotto(fabbrica, io, gruppo, nome="Latte UHT")
    giusto = await _prodotto(fabbrica, io, gruppo, nome="Latte intero")
    alias = await _alias(fabbrica, io, sbagliato, testo="LATTE UHT 1L")
    async with fabbrica() as session, session.begin():
        await cambia_prodotto(session, user_id=io, alias_id=alias, product_id=giusto)
    futura = await _riga_di(fabbrica, io)
    async with fabbrica() as session:
        receipt_id = await session.scalar(
            select(ReceiptLine.receipt_id).where(ReceiptLine.id == futura)
        )

    provider = ProviderFinto([])
    esito = await abbina_scontrino(fabbrica, provider, user_id=io, receipt_id=receipt_id)

    assert esito is not None
    (riga,) = esito.righe
    assert provider.chiamate == []
    assert (riga.passo, riga.product_id, riga.confidenza) == (Passo.ALIAS, giusto, Decimal(1))


async def _cerca(fabbrica: Fabbrica, user_id: uuid.UUID, testo: str) -> list[str]:
    async with fabbrica() as session:
        return [p.nome for p in await cerca_prodotti(session, user_id=user_id, testo=testo)]


async def test_la_ricerca_nel_catalogo_trova_per_nome_anche_a_trigrammi_solo_i_prodotti_dell_utente(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    await _prodotto(fabbrica, io, gruppo, nome="Latte intero UHT", marca="Granarolo")
    await _prodotto(fabbrica, io, gruppo, nome="Latte parzialmente scremato")
    await _prodotto(fabbrica, io, gruppo, nome="Biscotti frollini")
    await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), nome="Latte di capra")

    assert await _cerca(fabbrica, io, "latte") == [
        "Latte intero UHT",
        "Latte parzialmente scremato",
    ]
    # A trigrammi: un errore di battitura trova lo stesso il prodotto.
    assert await _cerca(fabbrica, io, "frolini") == ["Biscotti frollini"]
    assert await _cerca(fabbrica, io, "capra") == []
    # Testo vuoto (input svuotato): tutto il catalogo dell'utente, per nome.
    assert await _cerca(fabbrica, io, "") == [
        "Biscotti frollini",
        "Latte intero UHT",
        "Latte parzialmente scremato",
    ]
    (trovato,) = await _trovati(fabbrica, io, "intero")
    assert (trovato.marca, trovato.nome_gruppo) == ("Granarolo", "latte")


async def _trovati(fabbrica: Fabbrica, user_id: uuid.UUID, testo: str) -> list[Any]:
    async with fabbrica() as session:
        return list(await cerca_prodotti(session, user_id=user_id, testo=testo))


async def test_cambiare_verso_un_prodotto_non_dell_utente_o_su_un_alias_altrui_non_scrive_nulla(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    mio = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    alias = await _alias(fabbrica, io, mio)
    riga = await _riga_di(fabbrica, io, product_id=mio)
    suo = await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), nome="Suo")
    suo_alias = await _alias(fabbrica, altro, suo)
    confermato = await _alias(fabbrica, io, mio, testo="CONFERMATO", stato="rivisto")
    altro_mio = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io), nome="Altro")

    async with fabbrica() as session, session.begin():
        assert await cambia_prodotto(session, user_id=io, alias_id=alias, product_id=suo) is False
        assert (
            await cambia_prodotto(session, user_id=io, alias_id=suo_alias, product_id=mio) is False
        )
        assert await cambia_prodotto(session, user_id=io, alias_id=alias, product_id=mio) is False
        assert (
            await cambia_prodotto(session, user_id=io, alias_id=confermato, product_id=altro_mio)
            is False
        )

    assert (await _stato_alias(fabbrica, alias))[0] == "auto"
    assert (await _stato_alias(fabbrica, suo_alias))[0] == "auto"
    assert (await _stato_alias(fabbrica, confermato))[0] == "rivisto"
    assert (await _prodotto_della_riga(fabbrica, riga)).product_id == mio
    async with fabbrica() as session:
        conta = select(func.count()).where(
            ProductAlias.user_id.in_([io, altro]), ProductAlias.catena == "lidl"
        )
        assert await session.scalar(conta) == 3


# Cambia gruppo e gruppo nuovo (ticket 15).


async def _gruppo_del_prodotto(fabbrica: Fabbrica, product_id: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(
                select(Product.stato, Product.group_id, Product.dimensione_stimata).where(
                    Product.id == product_id
                )
            )
        ).one()


async def test_spostare_un_prodotto_in_un_gruppo_con_la_stessa_unita_base_lo_porta_a_rivisto(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    vecchio, nuovo = await _gruppo(fabbrica, io), await _gruppo(fabbrica, io)
    al_kg = await _gruppo(fabbrica, io, unita_base="kg")
    latte = await _prodotto(fabbrica, io, vecchio, dimensione_stimata=True)

    async with fabbrica() as session, session.begin():
        assert (
            await cambia_gruppo(
                session, user_id=io, product_id=latte, group_id=al_kg, controllo=CONTROLLO
            )
            is False
        )
    assert tuple(await _gruppo_del_prodotto(fabbrica, latte)) == ("auto", vecchio, True)

    async with fabbrica() as session, session.begin():
        assert (
            await cambia_gruppo(
                session, user_id=io, product_id=latte, group_id=nuovo, controllo=CONTROLLO
            )
            is True
        )
    # Rivisto, ma il formato stimato non è stato mostrato: resta stimato e da completare.
    assert tuple(await _gruppo_del_prodotto(fabbrica, latte)) == ("rivisto", nuovo, True)
    assert latte not in [e.id for e in await _elenco(fabbrica, io)]
    async with fabbrica() as session:
        assert latte in [p.id for p in await prodotti_da_completare(session, user_id=io)]


async def test_un_formato_stimato_di_un_prodotto_rivisto_si_conferma_a_parte(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(
        fabbrica, io, gruppo, stato="rivisto", attributi_verificati=True, dimensione_stimata=True
    )
    suo = await _prodotto(
        fabbrica, altro, await _gruppo(fabbrica, altro), stato="rivisto", dimensione_stimata=True
    )
    async with fabbrica() as session:
        assert [p.id for p in await prodotti_da_completare(session, user_id=io)] == [latte]

    async with fabbrica() as session, session.begin():
        assert await conferma_formato(session, user_id=io, product_id=suo) is False
        assert await conferma_formato(session, user_id=io, product_id=latte) is True

    assert tuple(await _gruppo_del_prodotto(fabbrica, latte)) == ("rivisto", gruppo, False)
    assert tuple(await _gruppo_del_prodotto(fabbrica, suo))[2] is True
    async with fabbrica() as session:
        assert await prodotti_da_completare(session, user_id=io) == []


async def _gruppo_letto(fabbrica: Fabbrica, group_id: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(select(ProductGroup).where(ProductGroup.id == group_id))
        ).scalar_one()


async def test_un_gruppo_nuovo_prende_la_durata_della_categoria_o_quella_scelta(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    vecchio = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, vecchio, dimensione_base=Decimal("1.5"))
    panna = await _prodotto(fabbrica, io, vecchio, nome="Panna")
    di_default = GruppoNuovo("Latte fresco", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 7)
    scelta = GruppoNuovo("Panna", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 12)

    async with fabbrica() as session, session.begin():
        primo = await sposta_in_gruppo_nuovo(
            session, user_id=io, product_id=latte, gruppo=di_default, controllo=CONTROLLO
        )
        secondo = await sposta_in_gruppo_nuovo(
            session, user_id=io, product_id=panna, gruppo=scelta, controllo=CONTROLLO
        )

    assert primo is not None and secondo is not None
    gruppo = await _gruppo_letto(fabbrica, primo)
    assert (gruppo.user_id, gruppo.nome, gruppo.categoria) == (io, "Latte fresco", "latte e panna")
    assert (gruppo.unita_base, gruppo.formato_riferimento) == ("L", Decimal("1.5"))
    assert (gruppo.tipo_durata, gruppo.durata_tipica_giorni) == ("durata_stimata", 7)
    assert (await _gruppo_letto(fabbrica, secondo)).durata_tipica_giorni == 12
    assert tuple(await _gruppo_del_prodotto(fabbrica, latte)) == ("rivisto", primo, False)
    assert (await _gruppo_del_prodotto(fabbrica, panna)).group_id == secondo


async def test_gruppi_e_prodotti_dell_altro_utente_non_si_toccano(fabbrica: Fabbrica) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    mio_gruppo = await _gruppo(fabbrica, io)
    mio = await _prodotto(fabbrica, io, mio_gruppo)
    suo_gruppo = await _gruppo(fabbrica, altro)
    suo = await _prodotto(fabbrica, altro, suo_gruppo)
    gruppo = GruppoNuovo("Latte", Categoria.LATTE_E_PANNA, TipoDurata.DURATA_STIMATA, 7)

    async with fabbrica() as session, session.begin():
        assert (
            await cambia_gruppo(
                session, user_id=io, product_id=mio, group_id=suo_gruppo, controllo=CONTROLLO
            )
            is False
        )
        assert (
            await cambia_gruppo(
                session, user_id=io, product_id=suo, group_id=mio_gruppo, controllo=CONTROLLO
            )
            is False
        )
        assert (
            await sposta_in_gruppo_nuovo(
                session, user_id=io, product_id=suo, gruppo=gruppo, controllo=CONTROLLO
            )
            is None
        )

    assert tuple(await _gruppo_del_prodotto(fabbrica, mio)) == ("auto", mio_gruppo, False)
    assert tuple(await _gruppo_del_prodotto(fabbrica, suo)) == ("auto", suo_gruppo, False)
    async with fabbrica() as session:
        conta = select(func.count()).where(ProductGroup.user_id.in_([io, altro]))
        assert await session.scalar(conta) == 2


# Correggi nome, marca, formato e attributi (ticket 16).


def _correzione(**altri: Any) -> Correzione:
    valori: dict[str, Any] = {
        "nome": "Latte UHT",
        "marca": "",
        "unita_di_vendita": "pezzo",
        "pezzi": "",
        "quantita": "1",
        "unita": "l",
        "attributi": (),
        "attributi_verificati": False,
    }
    letta = leggi_correzione(CampiCorrezione(**{**valori, **altri}))
    assert isinstance(letta, Correzione)
    return letta


async def _correggi(
    fabbrica: Fabbrica, user_id: uuid.UUID, product_id: uuid.UUID, correzione: Correzione
) -> bool | CampoNonValido:
    async with fabbrica() as session, session.begin():
        return await correggi_prodotto(
            session, user_id=user_id, product_id=product_id, correzione=correzione
        )


async def _prodotto_completo(fabbrica: Fabbrica, product_id: uuid.UUID) -> Product:
    async with fabbrica() as session:
        return (await session.execute(select(Product).where(Product.id == product_id))).scalar_one()


async def test_correggere_il_formato_stimato_lo_rende_affidabile_e_il_prezzo_entra_nella_vista(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    latte = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io), dimensione_stimata=True)
    await _riga(fabbrica, io, latte)
    assert await _prezzi_da_scontrino(fabbrica, latte) == []

    esito = await _correggi(
        fabbrica, io, latte, _correzione(nome="Latte UHT", marca="Bontà", pezzi="6", quantita="0,5")
    )

    assert esito is True
    letto = await _prodotto_completo(fabbrica, latte)
    assert (letto.stato, letto.dimensione_stimata, letto.marca) == ("rivisto", False, "Bontà")
    assert (letto.dimensione_originale_quantita, letto.dimensione_originale_unita) == (
        Decimal("3"),
        "l",
    )
    assert (letto.dimensione_base, letto.unita_base) == (Decimal("3"), "L")
    # 5,34 € per 3 L.
    assert await _prezzi_da_scontrino(fabbrica, latte) == [Decimal("1.7800")]
    assert latte not in [e.id for e in await _elenco(fabbrica, io)]


async def test_gli_attributi_diventano_verificati_solo_con_la_spunta(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    senza = await _prodotto(fabbrica, io, gruppo, nome="Senza", stato="rivisto")
    con = await _prodotto(fabbrica, io, gruppo, nome="Con", stato="rivisto")

    await _correggi(fabbrica, io, senza, _correzione(attributi=("lattosio",)))
    await _correggi(
        fabbrica, io, con, _correzione(attributi=("lattosio",), attributi_verificati=True)
    )

    letto = await _prodotto_letto(fabbrica, senza)
    assert (letto.attributi, letto.attributi_verificati) == (["lattosio"], False)
    letto = await _prodotto_letto(fabbrica, con)
    assert (letto.attributi, letto.attributi_verificati) == (["lattosio"], True)
    async with fabbrica() as session:
        assert [p.id for p in await prodotti_da_completare(session, user_id=io)] == [senza]


async def test_da_pezzo_a_peso_variabile_il_prodotto_e_al_kg_senza_formato(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    mele = await _prodotto(
        fabbrica,
        io,
        await _gruppo(fabbrica, io, unita_base="kg"),
        nome="Mele",
        dimensione_originale_quantita=Decimal("1"),
        dimensione_originale_unita="kg",
        dimensione_base=Decimal("1"),
        unita_base="kg",
    )

    assert await _correggi(fabbrica, io, mele, _correzione(unita_di_vendita="peso_variabile"))

    letto = await _prodotto_completo(fabbrica, mele)
    assert (letto.unita_di_vendita, letto.unita_base) == ("peso_variabile", "kg")
    assert (letto.dimensione_base, letto.dimensione_originale_quantita) == (None, None)


async def test_un_formato_incompatibile_col_gruppo_o_un_prodotto_altrui_non_si_scrivono(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    latte = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io), dimensione_stimata=True)
    suo = await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro), dimensione_stimata=True)

    esito = await _correggi(fabbrica, io, latte, _correzione(quantita="500", unita="g"))
    assert esito == CampoNonValido(
        "Il formato è in kg, ma il gruppo è in L: scegli un formato in L o cambia gruppo."
    )
    assert await _correggi(fabbrica, io, suo, _correzione(nome="Mio")) is False

    for prodotto in (latte, suo):
        letto = await _prodotto_completo(fabbrica, prodotto)
        assert (letto.stato, letto.dimensione_stimata, letto.nome) == ("auto", True, "Latte UHT")
        assert (letto.dimensione_base, letto.unita_base) == (Decimal("1"), "L")


# Rifiuta (ticket 17).


async def _job(fabbrica: Fabbrica, user_id: uuid.UUID) -> int:
    async with fabbrica() as session:
        return await session.scalar(select(func.count()).where(Job.user_id == user_id)) or 0


async def test_il_rifiuto_rifiuta_l_alias_e_rimanda_da_abbinare_le_righe_di_quella_catena(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    latte = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    alias = await _alias(fabbrica, io, latte, testo="LATTE UHT 1L")
    righe = [await _riga_di(fabbrica, io, product_id=latte) for _ in range(2)]
    eurospin = await _riga_di(fabbrica, io, catena="eurospin", product_id=latte)
    altro_testo = await _riga_di(fabbrica, io, testo="LATTE INTERO", product_id=latte)

    async with fabbrica() as session, session.begin():
        assert await rifiuta_abbinamento(session, user_id=io, alias_id=alias) is True

    assert (await _stato_alias(fabbrica, alias))[0] == "rifiutato"
    for riga in righe:
        letta = await _prodotto_della_riga(fabbrica, riga)
        assert (letta.product_id, letta.non_prodotto) == (None, False)
        assert (letta.stato, letta.fonte) == ("auto", "scontrino")
    assert (await _prodotto_della_riga(fabbrica, eurospin)).product_id == latte
    assert (await _prodotto_della_riga(fabbrica, altro_testo)).product_id == latte
    # Nessun riabbinamento automatico: niente `Job`, le righe restano da abbinare fino a
    # «riprova»; il prodotto resta nel catalogo.
    assert await _job(fabbrica, io) == 0
    assert (await _prodotto_completo(fabbrica, latte)).stato == "auto"
    assert alias not in [e.id for e in await _elenco(fabbrica, io)]


async def test_il_rifiuto_su_un_alias_dell_altro_utente_o_non_piu_auto_non_scrive_nulla(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    suo = await _prodotto(fabbrica, altro, await _gruppo(fabbrica, altro))
    suo_alias = await _alias(fabbrica, altro, suo)
    sua_riga = await _riga_di(fabbrica, altro, product_id=suo)
    mio = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    confermato = await _alias(fabbrica, io, mio, stato="rivisto")

    async with fabbrica() as session, session.begin():
        assert await rifiuta_abbinamento(session, user_id=io, alias_id=suo_alias) is False
        assert await rifiuta_abbinamento(session, user_id=io, alias_id=confermato) is False

    assert (await _stato_alias(fabbrica, suo_alias))[0] == "auto"
    assert (await _stato_alias(fabbrica, confermato))[0] == "rivisto"
    assert (await _prodotto_della_riga(fabbrica, sua_riga)).product_id == suo


# Prodotti rimasti senza righe né alias (revisione della feature).


async def test_un_prodotto_auto_rimasto_senza_righe_ne_alias_esce_dalla_coda_e_dai_candidati(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    latte = await _prodotto(fabbrica, io, gruppo, nome="latte uht 1l", in_uso=False)
    rivisto = await _prodotto(
        fabbrica, io, gruppo, nome="latte uht 1l", stato="rivisto", in_uso=False
    )
    alias = await _alias(fabbrica, io, latte)
    assert {e.id for e in await _elenco(fabbrica, io)} == {alias, latte}

    # Rifiutato l'unico testo, il prodotto creato dal matching non ha più righe né alias.
    async with fabbrica() as session, session.begin():
        assert await rifiuta_abbinamento(session, user_id=io, alias_id=alias)

    assert await _elenco(fabbrica, io) == []
    assert await _conta(fabbrica, io) == 0
    async with fabbrica() as session:
        candidati = await candidati_simili(
            session,
            user_id=io,
            catena=Catena.COOP,
            testo_grezzo="LATTE UHT 1L",
            testo_normalizzato="latte uht 1l",
        )
    # Il prodotto resta nel catalogo, ma per nome è candidato solo quello rivisto.
    assert [c.product_id for c in candidati] == [rivisto]
    async with fabbrica() as session:
        assert await session.scalar(select(Product.stato).where(Product.id == latte)) == "auto"


async def test_cambiando_il_prodotto_dell_unico_testo_il_vecchio_esce_dalla_coda(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    gruppo = await _gruppo(fabbrica, io)
    sbagliato = await _prodotto(fabbrica, io, gruppo, in_uso=False)
    giusto = await _prodotto(fabbrica, io, gruppo, nome="Latte intero", stato="rivisto")
    alias = await _alias(fabbrica, io, sbagliato)
    await _riga_di(fabbrica, io, product_id=sbagliato)
    assert sbagliato in {e.id for e in await _elenco(fabbrica, io)}

    async with fabbrica() as session, session.begin():
        assert await cambia_prodotto(session, user_id=io, alias_id=alias, product_id=giusto)

    assert sbagliato not in {e.id for e in await _elenco(fabbrica, io)}


# Righe messe da parte ed «È un prodotto».


async def _messa_da_parte(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    *,
    testo: str = "SACCHETTI GELO",
    catena: str = "lidl",
    data_ora: datetime | None = None,
    non_prodotto: bool = True,
) -> uuid.UUID:
    """Una riga che il matching ha messo da parte, in uno scontrino suo."""
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena=catena,
                data_ora=data_ora or datetime(2026, 11, 2, 9) + timedelta(minutes=next(_MINUTI)),
                totale=Decimal("1.50"),
            )
        )
        return await session.scalar(
            insert(ReceiptLine)
            .values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo,
                quantita=Decimal("2"),
                prezzo=Decimal("0.30"),
                non_prodotto=non_prodotto,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
            .returning(ReceiptLine.id)
        )


async def _messe_da_parte(fabbrica: Fabbrica, user_id: uuid.UUID, **opzioni: Any) -> list[Any]:
    async with fabbrica() as session:
        return list(await righe_messe_da_parte(session, user_id=user_id, **opzioni))


async def test_le_righe_messe_da_parte_sono_quelle_non_prodotto_dell_utente_dalle_piu_recenti(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    vecchia = await _messa_da_parte(fabbrica, io, data_ora=datetime(2026, 10, 1, 8, 30))
    recente = await _messa_da_parte(
        fabbrica, io, testo="SHOPPER", catena="coop", data_ora=datetime(2026, 11, 20, 18, 5)
    )
    # Non sono messe da parte: una da abbinare, una abbinata, una dell'altro utente.
    await _messa_da_parte(fabbrica, io, testo="LATTE", non_prodotto=False)
    latte = await _prodotto(fabbrica, io, await _gruppo(fabbrica, io))
    await _riga_di(fabbrica, io, product_id=latte)
    await _messa_da_parte(fabbrica, altro)

    righe = await _messe_da_parte(fabbrica, io)

    assert [r.id for r in righe] == [recente, vecchia]
    assert righe[0] == RigaMessaDaParte(
        id=recente,
        receipt_id=righe[0].receipt_id,
        testo_grezzo="SHOPPER",
        catena="coop",
        data_ora=datetime(2026, 11, 20, 18, 5),
        quantita=Decimal("2"),
        prezzo=Decimal("0.30"),
    )


async def test_le_righe_messe_da_parte_si_fermano_al_limite(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    righe = [await _messa_da_parte(fabbrica, io) for _ in range(3)]

    # Le più recenti: l'orario cresce con l'ordine di inserimento.
    assert [r.id for r in await _messe_da_parte(fabbrica, io, limite=2)] == righe[:0:-1]


async def _riga_letta(fabbrica: Fabbrica, riga: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(
                select(
                    ReceiptLine.receipt_id,
                    ReceiptLine.product_id,
                    ReceiptLine.non_prodotto,
                    ReceiptLine.prodotto_forzato,
                ).where(ReceiptLine.id == riga)
            )
        ).one()


async def test_e_un_prodotto_rimette_la_riga_tra_quelle_da_abbinare_e_la_forza(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    riga = await _messa_da_parte(fabbrica, io)
    receipt_id = (await _riga_letta(fabbrica, riga)).receipt_id

    async with fabbrica() as session, session.begin():
        assert await segna_come_prodotto(session, user_id=io, receipt_line_id=riga) == receipt_id

    letta = await _riga_letta(fabbrica, riga)
    assert (letta.product_id, letta.non_prodotto, letta.prodotto_forzato) == (None, False, True)
    assert await _messe_da_parte(fabbrica, io) == []
    # Da abbinare, forzata: il matching la legge e non la rimette da parte.
    async with fabbrica() as session:
        scontrino = await scontrino_da_abbinare(session, user_id=io, receipt_id=receipt_id)
    assert scontrino is not None
    assert [(r.id, r.prodotto_forzato) for r in scontrino.righe] == [(riga, True)]
    # Non è un elemento in revisione: il conteggio della home non cambia.
    assert await _conta(fabbrica, io) == 0


async def test_e_un_prodotto_su_una_riga_altrui_o_non_messa_da_parte_non_scrive_nulla(
    fabbrica: Fabbrica,
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    sua = await _messa_da_parte(fabbrica, altro)
    da_abbinare = await _messa_da_parte(fabbrica, io, testo="LATTE", non_prodotto=False)

    async with fabbrica() as session, session.begin():
        assert await segna_come_prodotto(session, user_id=io, receipt_line_id=sua) is None
        assert await segna_come_prodotto(session, user_id=io, receipt_line_id=da_abbinare) is None
        assert await segna_come_prodotto(session, user_id=io, receipt_line_id=uuid.uuid4()) is None

    assert (await _riga_letta(fabbrica, sua))[2:] == (True, False)
    assert (await _riga_letta(fabbrica, da_abbinare))[2:] == (False, False)
