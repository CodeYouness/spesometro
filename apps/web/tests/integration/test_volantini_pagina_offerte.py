"""Pagina `/offerte` e «non è questo» (ticket 10). Oggi è il 25/11/2026 (nicegui_main)."""

import sys
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto
from spesometro_db import crea_profilo
from spesometro_db.matching_offerte import abbina_offerte
from spesometro_db.models import Offer
from spesometro_db.volantini import ripristina_offerta, stacca_offerta
from sqlalchemy import insert, update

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


async def test_annulla_dopo_non_e_questo_ripristina_l_offerta(
    user: User, fabbrica: Fabbrica
) -> None:
    """Rifiniture 09b: «Annulla» in riga per 10 secondi rimette gruppo, prodotto e confidenza."""
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    flyer = await crea_flyer(fabbrica, UID)
    offerta = await _offerta(
        fabbrica, flyer, "Latte parzialmente scremato", group_id=gruppo, confidenza=Decimal("1")
    )
    [prima] = await righe(fabbrica, "SELECT * FROM offer WHERE id = :id", id=offerta)

    await entra(user)
    await user.open("/offerte")
    await user.should_see(marker=f"non-e-questo-{offerta}", retries=ATTESA)
    user.find(marker=f"non-e-questo-{offerta}").click()
    await user.should_see(marker="annulla-staccata", retries=ATTESA)
    await user.should_see("Offerta staccata dal gruppo.")

    user.find(marker="annulla-staccata").click()

    await user.should_see(marker=f"non-e-questo-{offerta}", retries=ATTESA)
    await user.should_not_see(marker="annulla-staccata")
    [dopo] = await righe(fabbrica, "SELECT * FROM offer WHERE id = :id", id=offerta)
    campi = ("group_id", "product_id", "confidenza", "stato", "gruppo_rifiutato_id")
    assert {c: dopo[c] for c in campi} == {c: prima[c] for c in campi}


MODULO_PAGINA = "spesometro_web.volantini.pagina_offerte"


async def _offerta_in_pagina(user: User, fabbrica: Fabbrica) -> uuid.UUID:
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    flyer = await crea_flyer(fabbrica, UID)
    offerta = await _offerta(
        fabbrica, flyer, "Latte parzialmente scremato", group_id=gruppo, confidenza=Decimal("1")
    )
    await entra(user)
    await user.open("/offerte")
    await user.should_see(marker=f"non-e-questo-{offerta}", retries=ATTESA)
    return offerta


async def _database_giu(*args: Any, **kwargs: Any) -> None:
    raise ConnectionRefusedError("pooler giù")


async def test_non_e_questo_col_database_giu_avvisa_e_l_offerta_resta(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[MODULO_PAGINA], "stacca_offerta", _database_giu)
    offerta = await _offerta_in_pagina(user, fabbrica)

    user.find(marker=f"non-e-questo-{offerta}").click()

    await user.should_see("Offerta non staccata: riprova tra poco.", retries=ATTESA)
    await user.should_see(marker=f"non-e-questo-{offerta}")
    await user.should_not_see(marker="annulla-staccata")


@pytest.mark.parametrize(
    ("ripristino", "messaggio"),
    [
        ("cambiata", "Offerta non ripristinata: nel frattempo è cambiata."),
        ("database_giu", "Offerta non ripristinata: riprova tra poco."),
    ],
)
async def test_annulla_non_riuscito_dopo_non_e_questo_avvisa(
    user: User,
    fabbrica: Fabbrica,
    monkeypatch: pytest.MonkeyPatch,
    ripristino: str,
    messaggio: str,
) -> None:
    async def cambiata(*args: Any, **kwargs: Any) -> bool:
        return False

    modulo = sys.modules[MODULO_PAGINA]
    finta = cambiata if ripristino == "cambiata" else _database_giu
    monkeypatch.setattr(modulo, "ripristina_offerta", finta)
    offerta = await _offerta_in_pagina(user, fabbrica)
    user.find(marker=f"non-e-questo-{offerta}").click()
    await user.should_see(marker="annulla-staccata", retries=ATTESA)

    user.find(marker="annulla-staccata").click()

    await user.should_see(messaggio, retries=ATTESA)
    await user.should_not_see(marker="annulla-staccata")


async def test_ripristina_offerta_non_scrive_se_nel_frattempo_e_cambiata(
    fabbrica: Fabbrica,
) -> None:
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    altro_gruppo = await crea_gruppo(fabbrica, "Latte intero")
    flyer = await crea_flyer(fabbrica, UID)
    offerta = await _offerta(
        fabbrica, flyer, "Latte parzialmente scremato", group_id=gruppo, confidenza=Decimal("1")
    )
    assert await stacca_offerta(fabbrica, user_id=uuid.uuid4(), offer_id=offerta) is None
    staccata = await stacca_offerta(fabbrica, user_id=UID, offer_id=offerta)
    assert staccata is not None and staccata.group_id == gruppo
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Offer).where(Offer.id == offerta).values(group_id=altro_gruppo)
        )

    assert await ripristina_offerta(fabbrica, user_id=UID, staccata=staccata) is False
    [riga] = await righe(fabbrica, "SELECT group_id FROM offer WHERE id = :id", id=offerta)
    assert riga["group_id"] == altro_gruppo


async def _due_acquisti_a_pezzo(fabbrica: Fabbrica, gruppo: uuid.UUID, prezzo: str) -> None:
    """Un prodotto al pezzo senza dimensione e due scontrini, a 10 giorni di distanza."""
    from datetime import datetime

    from sqlalchemy import text

    pid = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO product (id, user_id, nome, group_id, unita_di_vendita, unita_base,"
                " fonte) VALUES (:p, :u, 'pasta', :g, 'pezzo', 'pezzo', 'scontrino')"
            ),
            {"p": pid, "u": UID, "g": gruppo},
        )
        for giorno in (5, 15):
            rid = uuid.uuid4()
            await session.execute(
                text(
                    "INSERT INTO receipt (id, user_id, data_ora, catena, totale)"
                    " VALUES (:r, :u, :d, 'lidl', :t)"
                ),
                {"r": rid, "u": UID, "d": datetime(2026, 11, giorno, 18), "t": Decimal(prezzo)},
            )
            await session.execute(
                text(
                    "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita,"
                    " prezzo, sconto, product_id, fonte)"
                    " VALUES (:id, :u, :r, 'PASTA', 1, :p, 0, :pid, 'scontrino')"
                ),
                {"id": uuid.uuid4(), "u": UID, "r": rid, "p": Decimal(prezzo), "pid": pid},
            )


async def test_verdetto_a_confezione_minimo_tra_catene_e_abbinamento_automatico(
    user: User, fabbrica: Fabbrica
) -> None:
    gruppo = await crea_gruppo(fabbrica, "Pasta di semola", unita_base="pezzo")
    await _due_acquisti_a_pezzo(fabbrica, gruppo, "1.29")
    coop = await _offerta(
        fabbrica,
        await crea_flyer(fabbrica, UID, catena="coop"),
        "Spaghetti",
        group_id=gruppo,
        prezzo_confezione=Decimal("0.99"),
        prezzo_unitario=Decimal("1.98"),
        unita="kg",
        confezione_quantita=Decimal("0.5"),
        confezione_unita="kg",
        sconto_dichiarato=Decimal("23"),
    )
    lidl = await _offerta(
        fabbrica,
        await crea_flyer(fabbrica, UID, catena="lidl"),
        "Penne",
        group_id=gruppo,
        prezzo_confezione=Decimal("1.10"),
        prezzo_unitario=Decimal("2.20"),
        unita="kg",
        stato="rivisto",
    )

    await entra(user)
    await user.open("/offerte")
    await user.should_see(marker=f"verdetto-{coop}", retries=ATTESA)
    await user.should_see(
        "Conviene: −23% rispetto a quanto lo paghi di solito"
        " (tu paghi di solito 1,29 € a confezione, confronto a confezione)"
    )
    await user.should_see("per 500 g")
    await user.should_see("sconto dichiarato −23%")
    await user.should_see(marker=f"piu-bassa-{coop}")
    await user.should_see(marker=f"abbinamento-automatico-{coop}")
    await user.should_see("Abbinamento automatico")
    await user.should_not_see(marker=f"piu-bassa-{lidl}")
    await user.should_not_see(marker=f"abbinamento-automatico-{lidl}")
    await user.should_see(
        "Conviene: −15% rispetto a quanto lo paghi di solito"
        " (tu paghi di solito 1,29 € a confezione, confronto a confezione)"
    )


async def test_carta_non_dichiarata_e_storico_insufficiente(user: User, fabbrica: Fabbrica) -> None:
    gruppo = await crea_gruppo(fabbrica, "Latte parzialmente scremato")
    flyer = await crea_flyer(fabbrica, UID, catena="lidl")
    con_carta = await _offerta(
        fabbrica,
        flyer,
        "Latte PS",
        group_id=gruppo,
        prezzo_unitario=Decimal("0.99"),
        unita="L",
        condizione="carta_fedelta",
    )
    senza_storico = await _offerta(
        fabbrica, flyer, "Latte PS 6x1", group_id=gruppo, prezzo_unitario=Decimal("0.89"), unita="L"
    )

    await entra(user)
    await user.open("/offerte")
    await user.should_see(marker=f"verdetto-{con_carta}", retries=ATTESA)
    await user.should_see("Serve la carta fedeltà")
    await user.should_see(marker=f"verdetto-{senza_storico}")
    await user.should_see("Storico insufficiente")


async def test_home_le_offerte_che_ti_riguardano_prima_il_risparmio_maggiore(
    user: User, fabbrica: Fabbrica
) -> None:
    gruppo = await crea_gruppo(fabbrica, "Pasta di semola", unita_base="pezzo")
    await _due_acquisti_a_pezzo(fabbrica, gruppo, "1.29")
    flyer = await crea_flyer(fabbrica, UID, catena="coop")
    poco = await _offerta(
        fabbrica, flyer, "Penne", group_id=gruppo, prezzo_confezione=Decimal("1.10")
    )
    molto = await _offerta(
        fabbrica, flyer, "Spaghetti", group_id=gruppo, prezzo_confezione=Decimal("0.79")
    )
    cara = await _offerta(
        fabbrica, flyer, "Fusilli", group_id=gruppo, prezzo_confezione=Decimal("1.59")
    )

    await entra(user)
    await user.open("/")
    await user.should_see(marker="offerte-che-ti-riguardano", retries=ATTESA)
    await user.should_see(marker=f"offerta-home-{molto}")
    await user.should_see(marker=f"offerta-home-{poco}")
    await user.should_not_see(marker=f"offerta-home-{cara}")
    await user.should_see(marker="link-tutte-le-offerte")
    testi_in_ordine = [
        next(iter(user.find(marker=f"offerta-home-{o}").elements)).text for o in (molto, poco)
    ]
    assert testi_in_ordine[0].startswith("Coop, Spaghetti, 0,79 €: Conviene: −39%")
    assert testi_in_ordine[1].startswith("Coop, Penne, 1,10 €: Conviene: −15%")
    colonna = next(iter(user.find(marker="offerte-che-ti-riguardano").elements))
    ordine = [
        figlio.text
        for figlio in colonna.descendants()
        if isinstance(getattr(figlio, "text", None), str) and figlio.text.startswith("Coop,")
    ]
    assert ordine == testi_in_ordine
