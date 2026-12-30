"""Pagina `/magazzino` (ticket 06 di magazzino-lista, ticket 05 di magazzino-completo): utente di
test di NiceGUI, Postgres usa e getta.

Gruppi, prodotti e scontrini sintetici inseriti come li lascia il matching, per l'utente del
login finto (`UID`); poi `ricalcola_magazzino` scrive `inventory_item`. Oggi è il 25/11/2026,
dall'orologio fisso di `nicegui_main.py`. Gli aiuti di `packages/db` (`dati_magazzino`) non si
importano: i test di `apps` si raccolgono prima e il modulo non sarebbe ancora nel `sys.path`.
"""

import asyncio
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
from spesometro_db.magazzino import TIPO_RICALCOLO_MAGAZZINO, ricalcola_magazzino
from spesometro_db.models import (
    InventoryFeedback,
    InventoryItem,
    Job,
    Product,
    ProductGroup,
    Receipt,
    ReceiptLine,
)
from sqlalchemy import delete, insert, select, update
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
    await user.should_see(marker="email-utente", retries=20)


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


# --- Magazzino completo (ticket 05): livello, «È finito», scadenza, «Ricalcola ora» -----------

MODULO_PAGINA = "spesometro_web.magazzino.pagina_magazzino"


def _elemento(user: User, marker: str) -> object:
    with user:
        return user.find(marker=marker).elements.pop()


def _testo(user: User, marker: str) -> str:
    with user:
        return user.find(marker=marker).elements.pop().text


def _scrivi_data(user: User, group_id: uuid.UUID, testo: str) -> None:
    """Scrive nel campo «Scade il»: lo `user` di NiceGUI non sa digitare in un `ui.date_input`, il
    valore si imposta come farebbe il browser (`''` quando lo si svuota, NiceGUI 4.0)."""
    with user:
        user.find(marker=f"scadenza-{group_id}").elements.pop().value = testo


async def _scadenza_salvata(fabbrica: Fabbrica, group_id: uuid.UUID) -> date | None:
    async with fabbrica() as session:
        return await session.scalar(
            select(InventoryItem.scadenza_reale).where(InventoryItem.group_id == group_id)
        )


async def _carne(fabbrica: Fabbrica) -> uuid.UUID:
    """Un gruppo `scadenza_reale` comprato il 24/11: in casa (3 giorni senza data)."""
    carne = await _gruppo(
        fabbrica, "carne", unita_base="kg", tipo_durata="scadenza_reale", durata_tipica_giorni=None
    )
    prodotto = await _prodotto(fabbrica, carne, nome="Macinato", unita_base="kg")
    await _acquisto(fabbrica, prodotto, "2026-11-24")
    return carne


async def test_ogni_voce_mostra_livello_e_al_livello_2_la_quantita_senza_circa(
    user: User, fabbrica: Fabbrica
) -> None:
    # Quattro acquisti settimanali da 6 L: livello 2, «alta»; oggi resta circa metà confezione.
    acqua = await _gruppo(fabbrica, "acqua")
    bottiglie = await _prodotto(fabbrica, acqua, nome="Acqua 6 L", dimensione_base=Decimal("6"))
    for giorno in ("2026-11-01", "2026-11-08", "2026-11-15", "2026-11-22"):
        await _acquisto(fabbrica, bottiglie, giorno)
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"livello-{acqua}")
    assert _testo(user, f"livello-{acqua}") == "livello 2 · alta"
    assert _testo(user, f"livello-{latte}") == "livello 0 · bassa"
    testi_acqua = _testi_nella_riga(user, acqua)
    assert not any("≈" in testo for testo in testi_acqua)
    assert any(testo.endswith(" L") and testo[0].isdigit() for testo in testi_acqua)
    assert not _nella_riga(user, acqua, "stima-provvisoria")


async def test_e_finito_salva_il_feedback_e_la_voce_diventa_probabilmente_finita(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)
    await user.open(PERCORSO)
    assert _testo(user, f"stato-{latte}") == "in casa"

    user.find(marker=f"e-finito-{latte}").click()

    await user.should_not_see(marker=f"e-finito-{latte}", retries=20)
    assert _testo(user, f"stato-{latte}") == "probabilmente finito"
    async with fabbrica() as session:
        feedback = (await session.execute(select(InventoryFeedback))).all()
    assert [
        (f.InventoryFeedback.group_id, f.InventoryFeedback.giorno, f.InventoryFeedback.tipo)
        for f in feedback
    ] == [(latte, date(2026, 11, 25), "finito")]


async def test_annulla_dopo_e_finito_cancella_il_feedback_e_ricalcola(
    user: User, fabbrica: Fabbrica
) -> None:
    """Rifiniture 09b: «Annulla» in riga per 10 secondi toglie il feedback appena scritto."""
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"e-finito-{latte}").click()
    await user.should_see(marker="annulla-finito", retries=20)
    await user.should_see("«latte» segnato come finito.")
    assert _testo(user, f"stato-{latte}") == "probabilmente finito"

    user.find(marker="annulla-finito").click()

    await user.should_not_see(marker="annulla-finito", retries=20)
    await user.should_see(marker=f"e-finito-{latte}", retries=20)
    assert _testo(user, f"stato-{latte}") == "in casa"
    async with fabbrica() as session:
        assert (await session.execute(select(InventoryFeedback))).all() == []


async def test_e_finito_non_c_e_sulle_voci_gia_finite(user: User, fabbrica: Fabbrica) -> None:
    pane = await _gruppo(fabbrica, "pane", durata_tipica_giorni=2)
    await _acquisto(fabbrica, await _prodotto(fabbrica, pane, nome="Pane"), "2026-11-20")
    sale = await _gruppo(fabbrica, "sale", tipo_durata="non_deperibile", unita_base="kg")
    await _acquisto(
        fabbrica, await _prodotto(fabbrica, sale, nome="Sale", unita_base="kg"), "2026-11-24"
    )
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"e-finito-{sale}")
    await user.should_not_see(marker=f"e-finito-{pane}")


async def test_e_finito_non_c_e_sulle_voci_comprate_oggi(user: User, fabbrica: Fabbrica) -> None:
    # Oggi è il 25/11: un «È finito» oggi riguarderebbe la scorta di prima, non il latte nuovo.
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-25")
    sale = await _gruppo(fabbrica, "sale", tipo_durata="non_deperibile", unita_base="kg")
    await _acquisto(
        fabbrica, await _prodotto(fabbrica, sale, nome="Sale", unita_base="kg"), "2026-11-24"
    )
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"e-finito-{sale}")
    assert _testo(user, f"stato-{latte}") == "in casa"
    assert not _nella_riga(user, latte, f"e-finito-{latte}")


async def test_la_scadenza_si_salva_e_si_toglie(user: User, fabbrica: Fabbrica) -> None:
    carne = await _carne(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)
    await user.should_see(marker=f"scadenza-{carne}")

    _scrivi_data(user, carne, "2026-11-26")
    user.find(marker=f"salva-scadenza-{carne}").click()

    await user.should_see("Scadenza salvata.")
    assert await _scadenza_salvata(fabbrica, carne) == date(2026, 11, 26)
    with user:
        campo = user.find(marker=f"scadenza-{carne}").elements.pop()
    assert campo.value == "2026-11-26"  # ridisegnata dal database

    _scrivi_data(user, carne, "")
    user.find(marker=f"salva-scadenza-{carne}").click()

    await user.should_see("Scadenza tolta.")
    assert await _scadenza_salvata(fabbrica, carne) is None


async def test_la_scadenza_passata_vale_e_il_gruppo_risulta_finito(
    user: User, fabbrica: Fabbrica
) -> None:
    carne = await _carne(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)
    assert _testo(user, f"stato-{carne}") == "in casa"

    _scrivi_data(user, carne, "2026-11-24")
    user.find(marker=f"salva-scadenza-{carne}").click()

    await user.should_see("Scadenza salvata.")
    await user.should_not_see(marker=f"e-finito-{carne}", retries=20)
    assert _testo(user, f"stato-{carne}") == "probabilmente finito"


@pytest.mark.parametrize(
    ("testo", "messaggio"),
    [
        ("2026-11-20", "La scadenza non può essere prima dell'ultimo acquisto (24/11/2026)."),
        ("31/12/2026", "Data non valida"),
        ("2026-02-30", "Data non valida"),
    ],
)
async def test_una_scadenza_rifiutata_non_si_scrive(
    user: User, fabbrica: Fabbrica, testo: str, messaggio: str
) -> None:
    carne = await _carne(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    _scrivi_data(user, carne, testo)
    user.find(marker=f"salva-scadenza-{carne}").click()

    await user.should_see(messaggio)
    assert await _scadenza_salvata(fabbrica, carne) is None
    await user.should_see(marker=f"gruppo-{carne}")


async def test_la_scadenza_c_e_solo_per_i_gruppi_a_scadenza_reale(
    user: User, fabbrica: Fabbrica
) -> None:
    carne = await _carne(fabbrica)
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"scadenza-{carne}")
    assert not _nella_riga(user, latte, f"scadenza-{latte}")
    assert not _nella_riga(user, latte, f"salva-scadenza-{latte}")


async def test_non_lo_compri_piu_si_vede_finche_non_lo_ricompri(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _gruppo(fabbrica, "latte", non_lo_compro_piu_dal=date(2026, 11, 23))
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    pane = await _gruppo(fabbrica, "pane", non_lo_compro_piu_dal=date(2026, 11, 10))
    await _acquisto(fabbrica, await _prodotto(fabbrica, pane, nome="Pane"), "2026-11-22")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker=f"gruppo-{latte}")
    assert _nella_riga(user, latte, "non-lo-compri-piu")
    assert not _nella_riga(user, pane, "non-lo-compri-piu")


async def _ricalcoli(fabbrica: Fabbrica) -> list[Any]:
    async with fabbrica() as session:
        return list(
            (
                await session.execute(
                    select(Job.id, Job.user_id, Job.payload, Job.stato).where(
                        Job.tipo == TIPO_RICALCOLO_MAGAZZINO
                    )
                )
            ).all()
        )


async def test_ricalcola_ora_accoda_un_solo_job_e_a_job_chiuso_ridisegna(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="ricalcola-ora").click()

    await user.should_see(marker="ricalcolo-in-corso")
    await user.should_see("Ricalcolo in corso…")
    (job,) = await _ricalcoli(fabbrica)
    assert (job.user_id, job.payload, job.stato) == (UID, {"giorno": "2026-11-25"}, "pending")

    prima = _elemento(user, "ricalcolo-in-corso")
    user.find(marker="ricalcola-ora").click()  # un secondo clic ritrova lo stesso `Job`

    # Il clic gira in background: finito quando la scritta «in corso» è ridisegnata.
    for _ in range(50):
        if _elemento(user, "ricalcolo-in-corso") is not prima:
            break
        await asyncio.sleep(0.05)
    else:
        pytest.fail("il secondo clic non ha finito")
    assert [j.id for j in await _ricalcoli(fabbrica)] == [job.id]

    # Il worker non gira nei test: il `Job` si chiude a mano.
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job.id).values(stato="done"))

    await user.should_not_see(marker="ricalcolo-in-corso", retries=60)
    await user.should_see("Magazzino ricalcolato.")
    await user.should_see(marker=f"gruppo-{latte}")


async def test_ricalcola_ora_smette_di_aspettare_dopo_il_tempo_massimo(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _entra(user)
    # Il modulo della pagina di questo test è quello in `sys.modules` dopo il main file.
    monkeypatch.setattr(sys.modules[MODULO_PAGINA], "ATTESA_MASSIMA_RICALCOLO_S", 0.0)
    await user.open(PERCORSO)

    user.find(marker="ricalcola-ora").click()

    await user.should_see(marker="ricalcolo-lento", retries=60)
    await user.should_not_see(marker="ricalcolo-in-corso")
    assert len(await _ricalcoli(fabbrica)) == 1


async def test_ricalcola_ora_col_job_sparito_si_ferma_con_un_errore(
    user: User, fabbrica: Fabbrica
) -> None:
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="ricalcola-ora").click()
    await user.should_see(marker="ricalcolo-in-corso")
    (job,) = await _ricalcoli(fabbrica)
    async with fabbrica() as session, session.begin():
        await session.execute(delete(Job).where(Job.id == job.id))

    await user.should_see(marker="ricalcolo-sparito", retries=60)
    await user.should_see("Non trovo più il ricalcolo: ricarica la pagina e riprova.")
    await user.should_not_see(marker="ricalcolo-in-corso")
    await user.should_not_see("Magazzino ricalcolato.")


async def test_col_database_giu_e_finito_avvisa_e_la_pagina_resta(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)

    async def database_giu(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionRefusedError("pooler giù")

    monkeypatch.setattr(sys.modules[MODULO_PAGINA], "registra_feedback", database_giu)
    await user.open(PERCORSO)

    user.find(marker=f"e-finito-{latte}").click()

    await user.should_see("Non sono riuscito a salvarlo: riprova tra poco.")
    await user.should_see(marker=f"e-finito-{latte}")
    assert _testo(user, f"stato-{latte}") == "in casa"


async def test_annulla_col_database_giu_avvisa(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Code review: la riga «Annulla» sparisce al clic, ma l'avviso d'errore si vede lo stesso."""
    latte = await _gruppo(fabbrica, "latte")
    await _acquisto(fabbrica, await _prodotto(fabbrica, latte), "2026-11-22")
    await _entra(user)

    async def database_giu(*args: Any, **kwargs: Any) -> None:
        raise ConnectionRefusedError("pooler giù")

    monkeypatch.setattr(sys.modules[MODULO_PAGINA], "annulla_feedback", database_giu)
    await user.open(PERCORSO)
    user.find(marker=f"e-finito-{latte}").click()
    await user.should_see(marker="annulla-finito", retries=20)

    user.find(marker="annulla-finito").click()

    await user.should_see("Non sono riuscito a salvarlo: riprova tra poco.", retries=20)
    await user.should_not_see(marker="annulla-finito")
