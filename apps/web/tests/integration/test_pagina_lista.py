"""Pagina `/lista` (ticket 06 di lista-ottimizzata): utente di test di NiceGUI, Postgres usa e
getta, grafo con checkpointer in memoria (`nicegui_main.py`).

Oggi è il 25/11/2026, dall'orologio fisso di `nicegui_main.py`; l'utente è quello del login
finto (`UID`), col profilo creato dal `conftest.py`.
"""

import uuid
from datetime import date

import pytest
from nicegui import ElementFilter
from nicegui.testing import User
from spesometro_core import TipoFeedback
from spesometro_db.magazzino import segna_feedback
from spesometro_db.models import InventoryFeedback, ProductGroup, ShoppingList
from spesometro_web.lista.servizio import ServizioLista
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from apps.web.tests.integration.aiuti_lista import Fabbrica, acquisto, gruppo, offerta, prodotto

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/lista"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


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
    await user.should_see(marker="approvata-da-te")
    await user.should_see("Approvata da te,")
    await user.should_see(marker="copia")
    await user.should_see(marker="prepara")
    assert await _stati(fabbrica) == ["approvata"]
    # La lista approvata ha la stessa resa della proposta, in sola lettura (rifiniture 08).
    await user.should_see(marker="approvata-catena-coop")
    await user.should_see(marker=f"approvata-riga-{gid}")
    await user.should_see(marker="approvata-spiegazione")
    await user.should_see("l'ultima volta: Latte UHT 1 L")
    await user.should_not_see(marker=f"togli-{gid}")
    await user.should_not_see("+1 viaggio")

    await user.open(PERCORSO)  # anche a pagina riaperta, dallo `shopping_list`

    await user.should_see(marker=f"approvata-riga-{gid}")
    await user.should_see(marker="approvata-spiegazione")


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


# «Ne ho ancora» e «Non lo compro più» (ticket 06 di magazzino-completo, ADR 0029).


async def _feedback(fabbrica: Fabbrica, gid: uuid.UUID) -> list[tuple[date, str]]:
    async with fabbrica() as session:
        righe = await session.execute(
            select(InventoryFeedback.giorno, InventoryFeedback.tipo)
            .where(InventoryFeedback.user_id == UID, InventoryFeedback.group_id == gid)
            .order_by(InventoryFeedback.creato_il)
        )
        return [(r.giorno, r.tipo) for r in righe]


async def _ne_ho_ancora_il_12(fabbrica: Fabbrica, gid: uuid.UUID) -> None:
    """Un «Ne ho ancora» del 12/11, dopo l'ultimo acquisto (11/11): la settimana fuori lista è
    passata, il prossimo sarebbe il secondo di seguito."""
    async with fabbrica() as session, session.begin():
        assert await segna_feedback(
            session,
            user_id=UID,
            group_id=gid,
            tipo=TipoFeedback.NE_HO_ANCORA,
            oggi=date(2026, 11, 12),
        )


async def _prepara(user: User, gid: uuid.UUID) -> None:
    await _entra(user)
    await user.open(PERCORSO)
    user.find(marker="prepara").click()
    await user.should_see(marker=f"riga-{gid}")


async def test_ne_ho_ancora_salva_il_feedback_e_toglie_la_riga(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _latte_finito(fabbrica)
    pane = await _latte_finito(fabbrica, "pane")
    await _prepara(user, pane)

    user.find(marker=f"ne-ho-ancora-{pane}").click()

    await user.should_not_see(marker=f"riga-{pane}")
    await user.should_see(marker=f"riga-{latte}")
    assert not _c_e(user, "dialogo-non-lo-compro")
    assert await _feedback(fabbrica, pane) == [(date(2026, 11, 25), "ne_ho_ancora")]
    assert await _feedback(fabbrica, latte) == []


async def test_il_secondo_di_seguito_chiede_e_per_ora_no_salva(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _latte_finito(fabbrica)
    await _ne_ho_ancora_il_12(fabbrica, latte)
    await _prepara(user, latte)

    user.find(marker=f"ne-ho-ancora-{latte}").click()

    await user.should_see(marker="dialogo-non-lo-compro")
    await user.should_see("Non ti serve o non lo vuoi più?")
    assert await _feedback(fabbrica, latte) == [(date(2026, 11, 12), "ne_ho_ancora")]

    user.find(marker="per-ora-no").click()

    await user.should_not_see(marker=f"riga-{latte}")
    assert await _feedback(fabbrica, latte) == [
        (date(2026, 11, 12), "ne_ho_ancora"),
        (date(2026, 11, 25), "ne_ho_ancora"),
    ]
    async with fabbrica() as session:
        assert (
            await session.scalar(
                select(ProductGroup.non_lo_compro_piu_dal).where(ProductGroup.id == latte)
            )
            is None
        )


async def test_non_lo_compro_piu_scrive_la_data_e_il_gruppo_non_torna(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _latte_finito(fabbrica)
    await _ne_ho_ancora_il_12(fabbrica, latte)
    await _prepara(user, latte)

    user.find(marker=f"ne-ho-ancora-{latte}").click()
    await user.should_see(marker="dialogo-non-lo-compro")
    user.find(marker="non-lo-compro-piu").click()

    await user.should_see(marker="lista-vuota")
    async with fabbrica() as session:
        assert await session.scalar(
            select(ProductGroup.non_lo_compro_piu_dal).where(ProductGroup.id == latte)
        ) == date(2026, 11, 25)
    # Nessun feedback in più: «Non lo compro più» non è un consumo osservato.
    assert await _feedback(fabbrica, latte) == [(date(2026, 11, 12), "ne_ho_ancora")]

    user.find(marker="scarta").click()
    await user.should_see(marker="prepara")
    user.find(marker="prepara").click()

    await user.should_see(marker="lista-vuota")
    assert not _c_e(user, f"riga-{latte}")


async def test_ne_ho_ancora_col_database_giu_lascia_la_proposta(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    latte = await _latte_finito(fabbrica)
    await _prepara(user, latte)

    async def giu(*_: object) -> bool:
        raise OperationalError("INSERT", {}, OSError("connessione chiusa"))

    monkeypatch.setattr(ServizioLista, "ne_ho_ancora", lambda self, *a: giu(*a))

    user.find(marker=f"ne-ho-ancora-{latte}").click()

    await user.should_see("Non sono riuscito a salvarlo: riprova tra poco.")
    await user.should_see(marker=f"riga-{latte}")
    assert await _feedback(fabbrica, latte) == []


async def test_le_righe_di_sola_scorta_non_hanno_ne_ho_ancora(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _latte_finito(fabbrica)
    # Pasta in casa (comprata il 10 e il 24 in Coop a 2 €) e in offerta in Coop a 1 €: solo
    # scorta extra.
    pasta = await gruppo(
        fabbrica,
        UID,
        "pasta",
        unita_base="kg",
        categoria="pasta e riso",
        tipo_durata="non_deperibile",
        durata_tipica_giorni=None,
    )
    pid = await prodotto(fabbrica, UID, pasta, nome="Spaghetti 1 kg", unita_base="kg")
    for giorno in (10, 24):
        await acquisto(fabbrica, UID, pid, date(2026, 11, giorno), prezzo="2.00")
    await offerta(fabbrica, UID, pasta, catena="coop", prezzo_unitario="1.00", unita="kg")
    await _prepara(user, latte)

    await user.should_see(marker=f"riga-{pasta}:scorta")
    assert _c_e(user, f"togli-{pasta}:scorta")
    assert not _c_e(user, f"ne-ho-ancora-{pasta}:scorta")
    assert _c_e(user, f"ne-ho-ancora-{latte}")


async def test_una_quantita_non_valida_dice_perche_e_non_ricalcola(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _latte_finito(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)
    user.find(marker="prepara").click()
    await user.should_see(marker=f"riga-{latte}")

    user.find(marker=f"quantita-{latte}").clear().type("due")
    user.find(marker="ricalcola").click()

    await user.should_see("Quantità non valida per")
    assert await _stati(fabbrica) == ["proposta"]
