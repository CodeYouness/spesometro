"""Pagina `/magazzino` (ticket 06 di magazzino-lista): utente di test di NiceGUI, Postgres usa e
getta.

Gruppi, prodotti e scontrini sintetici inseriti come li lascia il matching, per l'utente del
login finto (`UID`); poi `ricalcola_magazzino` scrive `inventory_item`. Oggi è il 25/11/2026,
dall'orologio fisso di `nicegui_main.py`. Gli aiuti di `packages/db` (`dati_magazzino`) non si
importano: i test di `apps` si raccolgono prima e il modulo non sarebbe ancora nel `sys.path`.
"""

import itertools
import sys
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from nicegui import ElementFilter
from nicegui.testing import User
from spesometro_db import crea_profilo
from spesometro_db.magazzino import ricalcola_magazzino
from spesometro_db.models import Product, ProductGroup, Receipt, ReceiptLine
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/magazzino"

type Fabbrica = async_sessionmaker[AsyncSession]

# Un totale diverso per ogni scontrino: la chiave naturale del `Receipt` resta unica.
_TOTALI = itertools.count(1)


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _gruppo(
    fabbrica: Fabbrica, nome: str, user_id: uuid.UUID = UID, **altri: Any
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "nome": nome,
        "categoria": "latte e panna",
        "unita_base": "L",
        "tipo_durata": "durata_stimata",
        "durata_tipica_giorni": 7,
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup).values(**valori).returning(ProductGroup.id)
        )


async def _prodotto(
    fabbrica: Fabbrica, group_id: uuid.UUID, user_id: uuid.UUID = UID, **altri: Any
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "nome": "Latte UHT 1 L",
        "group_id": group_id,
        "unita_di_vendita": "pezzo",
        "dimensione_base": Decimal("1"),
        "unita_base": "L",
        "fonte": "scontrino",
        "stato": "rivisto",
        "confidenza": Decimal("0.900"),
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def _acquisto(
    fabbrica: Fabbrica,
    product_id: uuid.UUID,
    giorno: str,
    quantita: str = "1",
    user_id: uuid.UUID = UID,
) -> None:
    """Uno scontrino Lidl del giorno `giorno` (AAAA-MM-GG) con una riga di `product_id`."""
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena="lidl",
                data_ora=datetime.fromisoformat(f"{giorno}T10:00:00"),
                totale=Decimal(next(_TOTALI)),
            )
            .returning(Receipt.id)
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo="RIGA",
                quantita=Decimal(quantita),
                prezzo=Decimal("1.00"),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )


async def _ricalcola(fabbrica: Fabbrica, user_id: uuid.UUID = UID) -> None:
    async with fabbrica() as session, session.begin():
        await ricalcola_magazzino(session, user_id=user_id, oggi=date(2026, 11, 25))


def _ordine(user: User, *ids: uuid.UUID) -> list[uuid.UUID]:
    """I gruppi con questi id nell'ordine in cui la pagina li mostra."""
    elenco = user.find(marker="magazzino").elements.pop()
    figli = elenco.default_slot.children
    posizione = {i: figli.index(user.find(marker=f"gruppo-{i}").elements.pop()) for i in ids}
    return sorted(ids, key=posizione.__getitem__)


def _testi_nella_riga(user: User, group_id: uuid.UUID) -> set[str]:
    with user:
        return {
            str(getattr(e, "text", "")) for e in ElementFilter().within(marker=f"gruppo-{group_id}")
        }


def _nella_riga(user: User, group_id: uuid.UUID, marker: str) -> bool:
    with user:
        return bool(list(ElementFilter(marker=marker).within(marker=f"gruppo-{group_id}")))


async def test_il_magazzino_mostra_stato_stima_e_badge_in_ordine(
    user: User, fabbrica: Fabbrica
) -> None:
    # Livello 0, `durata_stimata` (7 giorni), comprato 3 giorni fa: in casa fino al 29/11.
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte, stato="auto"), "2026-11-22")
    # Livello 1 con 3 acquisti: 0,6 L al giorno, finisce il 1/12; oggi restano 6 − 2,4 = 3,6 L.
    acqua = await _gruppo(fabbrica, "acqua")
    bottiglie = await _prodotto(fabbrica, acqua, nome="Acqua 6 L", dimensione_base=Decimal("6"))
    for giorno in ("2026-11-01", "2026-11-11", "2026-11-21"):
        await _acquisto(fabbrica, bottiglie, giorno)
    # Livello 1 con 2 acquisti (0,5 L al giorno, finisce il 30/11): «≈» e «stima provvisoria».
    succo = await _gruppo(fabbrica, "succo")
    brick = await _prodotto(fabbrica, succo, nome="Succo 1 L")
    for giorno, quantita in (("2026-11-10", "5"), ("2026-11-20", "5")):
        await _acquisto(fabbrica, brick, giorno, quantita)
    # Livello 0, 2 giorni di durata, comprato il 20/11: probabilmente finito, in cima.
    pane = await _gruppo(fabbrica, "pane", durata_tipica_giorni=2)
    await _acquisto(fabbrica, await _prodotto(fabbrica, pane, nome="Pane"), "2026-11-20")
    # `non_deperibile` al livello 0: in fondo.
    sale = await _gruppo(fabbrica, "sale", tipo_durata="non_deperibile", unita_base="kg")
    await _acquisto(
        fabbrica,
        await _prodotto(fabbrica, sale, nome="Sale 1 kg", unita_base="kg"),
        "2026-11-24",
    )
    await _ricalcola(fabbrica)
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="magazzino")
    assert _ordine(user, latte, acqua, succo, pane, sale) == [pane, latte, succo, acqua, sale]
    with user:
        stati = {g: user.find(marker=f"stato-{g}").elements.pop().text for g in (latte, pane, sale)}
    assert stati == {
        latte: "in casa",
        pane: "probabilmente finito",
        sale: "consumo non ancora stimabile",
    }
    assert "≈ 3,6 L" in _testi_nella_riga(user, acqua)
    assert "ultimo acquisto: 21/11/2026" in _testi_nella_riga(user, acqua)
    assert not any("≈" in testo for testo in _testi_nella_riga(user, latte))
    assert any("≈" in testo for testo in _testi_nella_riga(user, succo))
    provvisorie = {
        g for g in (latte, acqua, succo, pane, sale) if _nella_riga(user, g, "stima-provvisoria")
    }
    assert provvisorie == {latte, succo, pane, sale}
    non_rivisti = {
        g for g in (latte, acqua, succo, pane, sale) if _nella_riga(user, g, "non-rivisto")
    }
    assert non_rivisti == {latte}


async def test_senza_inventory_item_la_pagina_lo_dice_e_non_mostra_l_altro_utente(
    user: User, fabbrica: Fabbrica
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    suo = await _gruppo(fabbrica, "latte dell'altro", user_id=altro)
    await _acquisto(
        fabbrica, await _prodotto(fabbrica, suo, user_id=altro), "2026-11-22", user_id=altro
    )
    await _ricalcola(fabbrica, altro)
    # Un gruppo dell'utente senza acquisti non ha `inventory_item`.
    await _gruppo(fabbrica, "latte")
    await _ricalcola(fabbrica)
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="magazzino-vuoto")
    await user.should_see("Nessun prodotto in magazzino: carica uno scontrino")
    await user.should_not_see(marker="magazzino")
    await user.should_not_see(marker=f"gruppo-{suo}")
    await user.should_not_see("latte dell'altro")


async def test_aprendo_la_pagina_entrano_le_righe_abbinate_senza_inventory_item(
    user: User, fabbrica: Fabbrica
) -> None:
    # Revisione, difetto 4: righe abbinate prima di questo ramo, o un ricalcolo fallito dopo il
    # matching. La pagina ricalcola all'apertura, prima di leggere.
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"gruppo-{latte}")
    await user.should_not_see(marker="magazzino-vuoto")


async def test_se_il_ricalcolo_all_apertura_fallisce_la_pagina_mostra_quello_che_c_e(
    user: User,
    fabbrica: Fabbrica,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _ricalcola(fabbrica)
    await _entra(user)

    async def ricalcolo_rotto(*args: Any, **kwargs: Any) -> None:
        raise OSError("pooler giù")

    # Il modulo che usa la pagina di questo test è quello in `sys.modules` dopo l'esecuzione del
    # main file (NiceGUI toglie i moduli delle pagine dopo ogni test), non quello di un import.
    monkeypatch.setattr(
        sys.modules["spesometro_web.ricalcolo"], "ricalcola_magazzino", ricalcolo_rotto
    )

    await user.open(PERCORSO)

    await user.should_see(marker=f"gruppo-{latte}")
    assert "Ricalcolo del magazzino non riuscito: OSError" in caplog.text


async def test_tre_acquisti_in_cinque_giorni_sono_livello_0_con_stima_provvisoria(
    user: User, fabbrica: Fabbrica
) -> None:
    # Revisione, difetto 5: meno di 7 giorni tra primo e ultimo acquisto → livello 0 con la
    # somma, e «stima provvisoria» anche con 3 acquisti. Yogurt da 10 giorni, ultimo il 22/11:
    # in casa, senza residuo «≈».
    yogurt = await _gruppo(fabbrica, "yogurt", unita_base="pezzo", durata_tipica_giorni=10)
    vasetto = await _prodotto(
        fabbrica, yogurt, nome="Yogurt", dimensione_base=None, unita_base=None
    )
    for giorno in ("2026-11-17", "2026-11-19", "2026-11-22"):
        await _acquisto(fabbrica, vasetto, giorno, "4")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"gruppo-{yogurt}")
    assert _nella_riga(user, yogurt, "stima-provvisoria")
    assert not any("≈" in testo for testo in _testi_nella_riga(user, yogurt))
