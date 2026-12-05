"""Pagina `/lista` (ticket 06 di lista-ottimizzata): utente di test di NiceGUI, Postgres usa e
getta, grafo con checkpointer in memoria (`nicegui_main.py`).

Oggi è il 25/11/2026, dall'orologio fisso di `nicegui_main.py`; l'utente è quello del login
finto (`UID`), col profilo creato dal `conftest.py`.
"""

import uuid
from datetime import date

from nicegui import ElementFilter
from nicegui.testing import User
from spesometro_db.models import ShoppingList
from sqlalchemy import select

from apps.web.tests.integration.aiuti_lista import Fabbrica, acquisto, gruppo, offerta, prodotto

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/lista"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _latte_finito(fabbrica: Fabbrica, nome: str = "latte", quantita: str = "2") -> uuid.UUID:
    """Un gruppo comprato due volte in Coop, finito al 25/11: entra in lista."""
    gid = await gruppo(fabbrica, UID, nome)
    pid = await prodotto(fabbrica, UID, gid)
    for giorno in (1, 11):
        await acquisto(
            fabbrica, UID, pid, date(2026, 11, giorno), quantita=quantita, prezzo=quantita
        )
    return gid


def _c_e(user: User, marker: str) -> bool:
    with user:
        return bool(list(ElementFilter(marker=marker)))


async def _stati(fabbrica: Fabbrica) -> list[str]:
    async with fabbrica() as session:
        return list(
            await session.scalars(
                select(ShoppingList.stato)
                .where(ShoppingList.user_id == UID)
                .order_by(ShoppingList.creata_il)
            )
        )


async def test_prepara_mostra_la_proposta_per_catena_e_approva(
    user: User, fabbrica: Fabbrica
) -> None:
    gid = await _latte_finito(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="prepara").click()

    await user.should_see(marker="lista")
    await user.should_see(marker="catena-coop")
    await user.should_see(marker=f"riga-{gid}")
    await user.should_see(marker="totale")
    await user.should_see(marker="spiegazione")
    await user.should_see("l'ultima volta: Latte UHT 1 L")
    await user.should_not_see(marker="approvata")

    user.find(marker="approva").click()

    await user.should_see(marker="approvata")
    await user.should_see(marker="copia")
    await user.should_see(marker="prepara")
    assert await _stati(fabbrica) == ["approvata"]


async def test_togli_e_quantita_ricalcolano_poi_scarta(user: User, fabbrica: Fabbrica) -> None:
    latte = await _latte_finito(fabbrica)
    pane = await _latte_finito(fabbrica, "pane")
    await _entra(user)
    await user.open(PERCORSO)
    user.find(marker="prepara").click()
    await user.should_see(marker=f"riga-{pane}")

    user.find(marker=f"togli-{pane}").click()

    await user.should_not_see(marker=f"riga-{pane}")
    await user.should_see(marker=f"riga-{latte}")

    campo = user.find(marker=f"quantita-{latte}")
    campo.clear().type("5")
    user.find(marker="ricalcola").click()

    await user.should_see(marker=f"riga-{latte}")
    with user:
        valori = [e.value for e in ElementFilter(marker=f"quantita-{latte}")]
    assert valori == ["5"]

    user.find(marker="scarta").click()

    await user.should_see(marker="prepara")
    await user.should_not_see(marker="lista")
    assert await _stati(fabbrica) == ["scartata"]


async def test_un_offerta_lidl_conveniente_divide_la_lista(user: User, fabbrica: Fabbrica) -> None:
    gid = await _latte_finito(fabbrica, quantita="10")
    # 0,50 €/L contro 1 €/L pagato in Coop (non anomalo), per circa 14 L: sopra la soglia.
    await offerta(fabbrica, UID, gid, prezzo_unitario="0.50")
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="prepara").click()

    await user.should_see(marker="catena-lidl")
    await user.should_see("in offerta")


async def test_senza_niente_da_comprare_la_proposta_e_vuota(user: User) -> None:
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="prepara").click()

    await user.should_see(marker="lista-vuota")
    user.find(marker="scarta").click()
    await user.should_see(marker="prepara")
