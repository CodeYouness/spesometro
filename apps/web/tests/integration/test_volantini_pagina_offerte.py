"""Pagina `/offerte` e «non è questo» (ticket 10). Oggi è il 25/11/2026 (nicegui_main)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto
from spesometro_db import crea_profilo
from spesometro_db.matching_offerte import abbina_offerte
from spesometro_db.models import Offer
from sqlalchemy import insert

from apps.web.tests.integration.aiuti_volantini import (
    ATTESA,
    UID,
    Fabbrica,
    crea_flyer,
    crea_gruppo,
    entra,
    righe,
    scrivi,
)


async def _offerta(
    fabbrica: Fabbrica, flyer_id: uuid.UUID, testo: str, *, user_id: uuid.UUID = UID, **campi: Any
) -> uuid.UUID:
    valori = {
        "user_id": user_id,
        "flyer_id": flyer_id,
        "pagina": 1,
        "testo_grezzo": testo,
        "prezzo_confezione": Decimal("1.29"),
        "validita_da": date(2026, 11, 23),
        "validita_a": date(2026, 11, 29),
        "fonte": "volantino",
        "fonte_id": flyer_id,
    } | campi
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Offer).values(**valori).returning(Offer.id))


async def test_offerte_valide_oggi_mappate_di_default_e_tutte_con_l_interruttore(
    user: User, fabbrica: Fabbrica
) -> None:
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    lidl = await crea_flyer(fabbrica, UID, catena="lidl")
    coop = await crea_flyer(fabbrica, UID, catena="coop")
    mappata = await _offerta(
        fabbrica,
        lidl,
        "Latte PS",
        marca="Milbona",
        group_id=gruppo,
        confidenza=Decimal("0.9"),
        prezzo_unitario=Decimal("1.29"),
        unita="L",
        condizione="carta_fedelta",
        limite_pezzi=4,
    )
    non_mappata = await _offerta(fabbrica, coop, "Detersivo")
    scaduta = await _offerta(
        fabbrica, lidl, "Scaduta", group_id=gruppo, validita_a=date(2026, 11, 24)
    )
    futura = await _offerta(
        fabbrica, lidl, "Futura", group_id=gruppo, validita_da=date(2026, 11, 26)
    )
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    di_altri = await _offerta(
        fabbrica, await crea_flyer(fabbrica, altro), "Di altri", user_id=altro
    )

    await entra(user)
    await user.open("/offerte")
    await user.should_see(marker=f"offerta-{mappata}", retries=ATTESA)
    await user.should_see("Milbona — Latte PS")
    await user.should_see("1,29 €/l")
    await user.should_see("con carta fedeltà, max 4 pezzi")
    await user.should_see("Gruppo: Latte parzialmente scremato")
    await user.should_see(marker="offerte-lidl")
    for nascosta in (non_mappata, scaduta, futura, di_altri):
        await user.should_not_see(marker=f"offerta-{nascosta}")

    scrivi(user, "offerte-tutte", True)
    await user.should_see(marker=f"offerta-{non_mappata}", retries=ATTESA)
    await user.should_see(marker="offerte-coop")
    await user.should_see("Gruppo: Non mappata")
    for nascosta in (scaduta, futura, di_altri):
        await user.should_not_see(marker=f"offerta-{nascosta}")


async def test_non_e_questo_stacca_l_offerta_e_la_riprova_non_la_riaggancia(
    user: User, fabbrica: Fabbrica
) -> None:
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    flyer = await crea_flyer(fabbrica, UID)
    offerta = await _offerta(
        fabbrica, flyer, "Latte parzialmente scremato", group_id=gruppo, confidenza=Decimal("1")
    )

    await entra(user)
    await user.open("/offerte")
    await user.should_see(marker=f"non-e-questo-{offerta}", retries=ATTESA)
    user.find(marker=f"non-e-questo-{offerta}").click()
    await user.should_not_see(marker=f"offerta-{offerta}", retries=ATTESA)

    [riga] = await righe(fabbrica, "SELECT * FROM offer WHERE id = :id", id=offerta)
    assert (riga["group_id"], riga["product_id"], riga["gruppo_rifiutato_id"], riga["stato"]) == (
        None,
        None,
        gruppo,
        "rifiutato",
    )
    assert riga["confidenza"] is None  # nulla finché non c'è un abbinamento
    scrivi(user, "offerte-tutte", True)
    await user.should_see(marker=f"offerta-{offerta}", retries=ATTESA)
    await user.should_see("Gruppo: Non mappata")

    # La riprova non la riaggancia allo stesso gruppo, pur identico nel nome.
    esito = await abbina_offerte(
        fabbrica, ProviderFinto([]), user_id=UID, valide_il=date(2026, 11, 25)
    )
    assert esito.abbinate == 0
    [riga] = await righe(fabbrica, "SELECT group_id FROM offer WHERE id = :id", id=offerta)
    assert riga["group_id"] is None
