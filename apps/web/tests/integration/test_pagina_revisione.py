"""Pagina della coda di revisione (ticket 13; azioni dei ticket 14–17): utente di test di
NiceGUI, Postgres usa e getta.

Il catalogo si prepara inserendo prodotti, gruppi e alias `auto` come li scrive il matching,
per l'utente del login finto (`UID`). Dati sintetici. Si guarda ciò che vede l'utente.
"""

import uuid
from decimal import Decimal
from typing import Any

from nicegui import ui
from nicegui.testing import User
from spesometro_db.models import Product, ProductAlias, ProductGroup
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/revisione"

type Fabbrica = async_sessionmaker[AsyncSession]


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _prodotto(fabbrica: Fabbrica, **altri: Any) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        gruppo = await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=UID,
                nome="latte",
                categoria="latte e panna",
                unita_base="L",
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
            .returning(ProductGroup.id)
        )
        valori = {
            "user_id": UID,
            "nome": "Latte UHT",
            "group_id": gruppo,
            "unita_di_vendita": "pezzo",
            "dimensione_originale_quantita": Decimal("1.5"),
            "dimensione_originale_unita": "L",
            "dimensione_base": Decimal("1.5"),
            "unita_base": "L",
            "attributi": ["lattosio"],
            "fonte": "scontrino",
            "stato": "auto",
            "confidenza": Decimal("0.900"),
            "dimensione_stimata": True,
            **altri,
        }
        return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def _alias(fabbrica: Fabbrica, product_id: uuid.UUID, **altri: Any) -> uuid.UUID:
    valori = {
        "user_id": UID,
        "testo_grezzo": "LATTE UHT",
        "testo_normalizzato": "latte uht",
        "catena": "lidl",
        "product_id": product_id,
        "fonte": "scontrino",
        "stato": "auto",
        "confidenza": Decimal("0.600"),
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductAlias).values(**valori).returning(ProductAlias.id)
        )


def _ordine(user: User, *ids: uuid.UUID) -> list[uuid.UUID]:
    """Gli elementi con questi id nell'ordine in cui la pagina li mostra."""
    elenco = user.find(marker="elenco-revisione").elements.pop()
    figli = elenco.default_slot.children
    posizione = {i: figli.index(user.find(marker=f"elemento-{i}").elements.pop()) for i in ids}
    return sorted(ids, key=posizione.__getitem__)


async def test_senza_sessione_la_pagina_rimanda_al_login(user: User) -> None:
    await user.open(PERCORSO)

    await user.should_see(marker="accedi")
    await user.should_not_see(marker="elenco-revisione")
    await user.should_not_see(marker="revisione-vuota")


async def test_la_pagina_mostra_gli_elementi_auto_con_badge_formato_stimato_e_da_verificare(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    alias = await _alias(fabbrica, latte)
    await _entra(user)

    await user.open(PERCORSO)

    assert len(user.find(marker="elemento-revisione").elements) == 2
    assert len(user.find(marker="non-rivisto").elements) == 2
    # A confidenza crescente: prima l'abbinamento (0,6), poi il prodotto (0,9).
    assert _ordine(user, alias, latte) == [alias, latte]
    await user.should_see("«LATTE UHT» (Lidl) → Latte UHT")
    await user.should_see(marker="formato-stimato")
    await user.should_see("Formato stimato: 1,5 L")
    await user.should_see("Attributi: lattosio")
    await user.should_see(marker=f"da-verificare-{latte}")


async def _stati(fabbrica: Fabbrica, alias: uuid.UUID, prodotto: uuid.UUID) -> tuple[str, str]:
    async with fabbrica() as session:
        stato_alias = await session.scalar(
            select(ProductAlias.stato).where(ProductAlias.id == alias)
        )
        stato_prodotto = await session.scalar(select(Product.stato).where(Product.id == prodotto))
    return stato_alias, stato_prodotto


async def test_il_pulsante_di_conferma_toglie_l_elemento_dall_elenco(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    alias = await _alias(fabbrica, latte)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"conferma-{alias}").click()

    await user.should_not_see(marker=f"elemento-{alias}")
    await user.should_see(marker=f"elemento-{latte}")
    assert await _stati(fabbrica, alias, latte) == ("rivisto", "auto")

    user.find(marker=f"conferma-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    await user.should_see(marker="revisione-vuota")
    assert await _stati(fabbrica, alias, latte) == ("rivisto", "rivisto")


async def test_un_prodotto_confermato_resta_da_verificare_negli_attributi(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"conferma-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    # Fuori dalla coda, senza badge «non rivisto», ma gli attributi restano da verificare.
    await user.should_see(marker="attributi-da-verificare")
    await user.should_see(marker=f"da-verificare-{latte}")
    await user.should_not_see(marker="non-rivisto")
    await user.should_see("Formato: 1,5 L")


# Cambia prodotto (ticket 14).


def _dialogo(user: User, marker: str) -> ui.dialog:
    (dialogo,) = user.find(marker=marker).elements
    assert isinstance(dialogo, ui.dialog)
    return dialogo


async def _prodotto_dell_alias(fabbrica: Fabbrica, alias: uuid.UUID) -> tuple[str, uuid.UUID]:
    async with fabbrica() as session:
        riga = (
            await session.execute(
                select(ProductAlias.stato, ProductAlias.product_id).where(ProductAlias.id == alias)
            )
        ).one()
    return riga.stato, riga.product_id


async def test_cercare_scegliere_e_confermare_un_altro_prodotto_toglie_l_abbinamento(
    user: User, fabbrica: Fabbrica
) -> None:
    sbagliato = await _prodotto(fabbrica, stato="rivisto")
    giusto = await _prodotto(fabbrica, nome="Latte intero", stato="rivisto")
    biscotti = await _prodotto(fabbrica, nome="Biscotti", stato="rivisto")
    alias = await _alias(fabbrica, sbagliato)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-prodotto-{alias}").click()
    # Aperto, il dialogo mostra il catalogo, senza il prodotto dell'abbinamento.
    await user.should_see(marker=f"scegli-prodotto-{biscotti}")
    assert _dialogo(user, f"dialogo-cambia-prodotto-{alias}").value is True
    await user.should_not_see(marker=f"scegli-prodotto-{sbagliato}")
    user.find(marker=f"cerca-prodotto-{alias}").type("intero")
    user.find(marker=f"cerca-{alias}").click()
    await user.should_not_see(marker=f"scegli-prodotto-{biscotti}")
    user.find(marker=f"scegli-prodotto-{giusto}").click()
    await user.should_see("Scelto: Latte intero")
    user.find(marker=f"conferma-cambio-{alias}").click()

    await user.should_not_see(marker=f"elemento-{alias}")
    assert await _prodotto_dell_alias(fabbrica, alias) == ("rifiutato", sbagliato)


async def test_chiudere_il_dialogo_del_cambio_prodotto_non_cambia_nulla(
    user: User, fabbrica: Fabbrica
) -> None:
    sbagliato = await _prodotto(fabbrica, stato="rivisto")
    giusto = await _prodotto(fabbrica, nome="Latte intero", stato="rivisto")
    alias = await _alias(fabbrica, sbagliato)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-prodotto-{alias}").click()
    # Aperto, il dialogo mostra il catalogo (ricerca vuota): si sceglie senza confermare.
    await user.should_see(marker=f"scegli-prodotto-{giusto}")
    user.find(marker=f"scegli-prodotto-{giusto}").click()
    # Mousedown fuori (Quasar 2.35): il dialogo si chiude senza conferma.
    _dialogo(user, f"dialogo-cambia-prodotto-{alias}").value = False

    await user.should_see(marker=f"elemento-{alias}")
    assert await _prodotto_dell_alias(fabbrica, alias) == ("auto", sbagliato)
