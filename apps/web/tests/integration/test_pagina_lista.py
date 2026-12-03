"""Pagina `/lista` (ticket 07 di magazzino-lista): utente di test di NiceGUI, Postgres usa e
getta.

Gruppi, prodotti e scontrini sintetici inseriti come li lascia il matching, per l'utente del
login finto (`UID`); poi `ricalcola_magazzino` scrive `inventory_item`. Oggi è il 25/11/2026,
dall'orologio fisso di `nicegui_main.py`. Gli aiuti di `packages/db` (`dati_magazzino`) non si
importano: i test di `apps` si raccolgono prima e il modulo non sarebbe ancora nel `sys.path`.
"""

import itertools
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from nicegui import ElementFilter
from nicegui.testing import User
from spesometro_db import crea_profilo
from spesometro_db.magazzino import ricalcola_magazzino
from spesometro_db.models import Product, ProductGroup, Receipt, ReceiptLine
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/lista"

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
    catena: str = "lidl",
    user_id: uuid.UUID = UID,
) -> None:
    """Uno scontrino di `catena` del giorno `giorno` (AAAA-MM-GG) con una riga di `product_id`."""
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena=catena,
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
        await ricalcola_magazzino(session, user_id=user_id)


def _testi_dentro(user: User, marker: str) -> set[str]:
    with user:
        return {str(getattr(e, "text", "")) for e in ElementFilter().within(marker=marker)}


def _dentro(user: User, marker: str, dentro: str) -> bool:
    with user:
        return bool(list(ElementFilter(marker=marker).within(marker=dentro)))


async def test_la_lista_divide_per_catena_le_voci_che_finiscono_entro_7_giorni(
    user: User, fabbrica: Fabbrica
) -> None:
    # Livello 0, 7 giorni di durata, 2 × 0,5 L da Lidl 6 giorni fa: finisce il 26/11, in lista
    # con 1 L × 14 / 7 = 2 L.
    latte = await _gruppo(fabbrica, "latte")
    latte_ps = await _prodotto(
        fabbrica,
        latte,
        nome="Latte PS",
        dimensione_base=Decimal("0.5"),
        dimensione_originale_quantita=Decimal("0.5"),
        dimensione_originale_unita="L",
        stato="auto",
    )
    await _acquisto(fabbrica, latte_ps, "2026-11-19", quantita="2")
    # Livello 1, 0,3 L al giorno: oggi restano 4,8 L, ancora coperto oltre i 7 giorni.
    acqua = await _gruppo(fabbrica, "acqua")
    bottiglie = await _prodotto(fabbrica, acqua, nome="Acqua 6 L", dimensione_base=Decimal("6"))
    for giorno in ("2026-11-01", "2026-11-21"):
        await _acquisto(fabbrica, bottiglie, giorno)
    # `non_deperibile` al livello 0: mai in lista.
    sale = await _gruppo(fabbrica, "sale", tipo_durata="non_deperibile", unita_base="kg")
    await _acquisto(
        fabbrica, await _prodotto(fabbrica, sale, nome="Sale", unita_base="kg"), "2026-11-10"
    )
    # A peso, 5 giorni di durata, comprate in un altro negozio 4 giorni fa: 0,812 × 14 / 5 kg.
    banane = await _gruppo(fabbrica, "banane", unita_base="kg", durata_tipica_giorni=5)
    a_peso = await _prodotto(
        fabbrica,
        banane,
        nome="Banane",
        unita_di_vendita="peso_variabile",
        dimensione_base=None,
        unita_base="kg",
    )
    await _acquisto(fabbrica, a_peso, "2026-11-21", quantita="0.812", catena="altra")
    await _ricalcola(fabbrica)
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="lista")
    await user.should_see(marker="criterio")
    await user.should_see(
        "Divisa per il negozio dell'ultimo acquisto; il confronto tra offerte arriva dopo"
    )
    sezioni = user.find(marker="lista").elements.pop().default_slot.children
    assert sezioni == [
        user.find(marker="catena-lidl").elements.pop(),
        user.find(marker="catena-altra").elements.pop(),
    ]
    assert _dentro(user, f"voce-{latte}", "catena-lidl")
    assert {"Lidl", "latte", "≈ 2 L", "l'ultima volta: Latte PS 0,5 L × 2"} <= _testi_dentro(
        user, "catena-lidl"
    )
    assert _dentro(user, "stima-provvisoria", f"voce-{latte}")
    assert _dentro(user, "non-rivisto", f"voce-{latte}")
    assert _dentro(user, f"voce-{banane}", "catena-altra")
    assert {
        "Altro negozio",
        "banane",
        "≈ 2,3 kg",
        "l'ultima volta: Banane ≈ 0,8 kg",
    } <= _testi_dentro(user, "catena-altra")
    assert not _dentro(user, "non-rivisto", f"voce-{banane}")
    await user.should_not_see(marker=f"voce-{acqua}")
    await user.should_not_see(marker=f"voce-{sale}")


async def test_senza_voci_la_lista_lo_dice_e_non_mostra_l_altro_utente(
    user: User, fabbrica: Fabbrica
) -> None:
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    suo = await _gruppo(fabbrica, "latte dell'altro", user_id=altro)
    await _acquisto(
        fabbrica, await _prodotto(fabbrica, suo, user_id=altro), "2026-11-19", user_id=altro
    )
    await _ricalcola(fabbrica, altro)
    # Comprato ieri: nei giorni di attesa dopo l'acquisto non entra.
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-24")
    await _ricalcola(fabbrica)
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="lista-vuota")
    await user.should_see("Niente da comprare nei prossimi 7 giorni")
    await user.should_not_see(marker="lista")
    await user.should_not_see(marker=f"voce-{suo}")
    await user.should_not_see(marker=f"voce-{latte}")


async def test_aprendo_la_lista_entrano_le_righe_abbinate_senza_inventory_item(
    user: User, fabbrica: Fabbrica
) -> None:
    # Revisione, difetto 4: la lista ricalcola all'apertura, come `/magazzino`. Pane da 2
    # giorni comprato il 20/11: già finito, in lista.
    pane = await _gruppo(fabbrica, "pane", durata_tipica_giorni=2)
    await _acquisto(fabbrica, await _prodotto(fabbrica, pane, nome="Pane"), "2026-11-20")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"voce-{pane}")
