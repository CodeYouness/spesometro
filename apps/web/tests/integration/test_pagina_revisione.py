"""Pagina della coda di revisione (ticket 13; azioni dei ticket 14–17; righe messe da parte ed
«È un prodotto»): utente di test di NiceGUI, Postgres usa e getta.

Il catalogo si prepara inserendo prodotti, gruppi e alias `auto` come li scrive il matching,
per l'utente del login finto (`UID`). Dati sintetici. Si guarda ciò che vede l'utente.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_db import crea_profilo
from spesometro_db.models import Job, Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_web.matching import TIPO_MATCHING, payload_matching
from sqlalchemy import insert, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/revisione"

type Fabbrica = async_sessionmaker[AsyncSession]


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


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
        product_id = await session.scalar(insert(Product).values(**valori).returning(Product.id))
    # In uso: un prodotto `auto` senza righe né alias non rifiutati non è in revisione
    # (`catalogo.prodotto_in_uso`). L'alias `rivisto` di un'altra catena non entra in coda.
    testo = f"IN USO {product_id}"
    await _alias(fabbrica, product_id, testo_grezzo=testo, catena="altra", stato="rivisto")
    return product_id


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
    await user.should_see(marker="da-completare")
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


async def test_un_prodotto_incompatibile_con_le_righe_blocca_il_cambio_col_suo_messaggio(
    user: User, fabbrica: Fabbrica
) -> None:
    banane = await _prodotto(
        fabbrica,
        nome="Banane",
        unita_di_vendita="peso_variabile",
        unita_base="kg",
        dimensione_base=None,
        dimensione_originale_quantita=None,
        dimensione_originale_unita=None,
        stato="rivisto",
    )
    confezione = await _prodotto(fabbrica, nome="Banane bio 1 kg", stato="rivisto")
    alias = await _alias(fabbrica, banane, testo_grezzo="BANANE", testo_normalizzato="banane")
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=UID,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 9),
                totale=Decimal("2.00"),
            )
            .returning(Receipt.id)
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=UID,
                receipt_id=receipt_id,
                testo_grezzo="BANANE",
                quantita=Decimal("1.250"),
                prezzo=Decimal("2.00"),
                product_id=banane,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-prodotto-{alias}").click()
    await user.should_see(marker=f"scegli-prodotto-{confezione}")
    user.find(marker=f"scegli-prodotto-{confezione}").click()
    user.find(marker=f"conferma-cambio-{alias}").click()

    await user.should_see("Il prodotto scelto non è compatibile con le righe")
    assert _dialogo(user, f"dialogo-cambia-prodotto-{alias}").value is True
    assert await _prodotto_dell_alias(fabbrica, alias) == ("auto", banane)


# Cambia gruppo e gruppo nuovo (ticket 15).


async def _gruppo(
    fabbrica: Fabbrica, nome: str, *, unita_base: str = "L", **altri: Any
) -> uuid.UUID:
    valori = {
        "user_id": UID,
        "nome": nome,
        "categoria": "latte e panna",
        "unita_base": unita_base,
        "tipo_durata": "durata_stimata",
        "durata_tipica_giorni": 7,
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup).values(**valori).returning(ProductGroup.id)
        )


async def _gruppo_del_prodotto(fabbrica: Fabbrica, prodotto: uuid.UUID) -> tuple[str, uuid.UUID]:
    async with fabbrica() as session:
        riga = (
            await session.execute(
                select(Product.stato, Product.group_id).where(Product.id == prodotto)
            )
        ).one()
    return riga.stato, riga.group_id


async def test_spostare_il_prodotto_in_un_altro_gruppo_dal_dialogo_lo_toglie_dall_elenco(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    in_litri = await _gruppo(fabbrica, "latte fresco")
    al_kg = await _gruppo(fabbrica, "formaggi", unita_base="kg")
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    suo = await _gruppo(fabbrica, "suo", user_id=altro)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-gruppo-{latte}").click()
    await user.should_see(marker=f"scegli-gruppo-{in_litri}")
    assert _dialogo(user, f"dialogo-cambia-gruppo-{latte}").value is True
    # Solo i gruppi dell'utente con la stessa `unità_base` del prodotto.
    await user.should_not_see(marker=f"scegli-gruppo-{al_kg}")
    await user.should_not_see(marker=f"scegli-gruppo-{suo}")
    user.find(marker=f"scegli-gruppo-{in_litri}").click()
    await user.should_see("Scelto: latte fresco")
    user.find(marker=f"conferma-gruppo-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    assert await _gruppo_del_prodotto(fabbrica, latte) == ("rivisto", in_litri)


async def _spesa_di_oggi(fabbrica: Fabbrica, costo: str) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Job).values(
                user_id=UID,
                tipo="estrazione_scontrino",
                payload={},
                stato="done",
                risultato={"costo_usd": costo, "pagato_il": "2026-11-25T11:00:00Z"},
            )
        )


async def _riprove_delle_offerte(fabbrica: Fabbrica) -> int:
    async with fabbrica() as session:
        riprove = await session.scalars(select(Job.id).where(Job.tipo == "matching_offerte_valide"))
        return len(riprove.all())


@pytest.mark.parametrize(("costo", "accodati"), [("0.10", 1), ("1.00", 0)])
async def test_al_tetto_di_spesa_lo_spostamento_si_salva_e_le_offerte_non_si_riabbinano(
    user: User, fabbrica: Fabbrica, costo: str, accodati: int
) -> None:
    latte = await _prodotto(fabbrica)
    altro = await _gruppo(fabbrica, "latte fresco")
    await _spesa_di_oggi(fabbrica, costo)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-gruppo-{latte}").click()
    await user.should_see(marker=f"scegli-gruppo-{altro}")
    user.find(marker=f"scegli-gruppo-{altro}").click()
    user.find(marker=f"conferma-gruppo-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    assert await _gruppo_del_prodotto(fabbrica, latte) == ("rivisto", altro)
    assert await _riprove_delle_offerte(fabbrica) == accodati


@pytest.mark.parametrize(("costo", "accodati"), [("0.10", 1), ("1.00", 0)])
async def test_al_tetto_di_spesa_il_gruppo_nuovo_si_crea_e_le_offerte_non_si_riabbinano(
    user: User, fabbrica: Fabbrica, costo: str, accodati: int
) -> None:
    latte = await _prodotto(fabbrica)
    await _spesa_di_oggi(fabbrica, costo)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-gruppo-{latte}").click()
    user.find(marker=f"nome-gruppo-{latte}").type("Latte a lunga conservazione")
    (categoria,) = user.find(marker=f"categoria-gruppo-{latte}").elements
    categoria.value = "latte e panna"
    user.find(marker=f"crea-gruppo-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    assert (await _gruppo_del_prodotto(fabbrica, latte))[0] == "rivisto"
    assert await _riprove_delle_offerte(fabbrica) == accodati


async def test_creare_un_gruppo_nuovo_dal_dialogo_ci_sposta_il_prodotto(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-gruppo-{latte}").click()
    user.find(marker=f"nome-gruppo-{latte}").type("Latte a lunga conservazione")
    # La categoria eredita tipo di durata e durata tipica; la durata si può cambiare.
    (categoria,) = user.find(marker=f"categoria-gruppo-{latte}").elements
    categoria.value = "latte e panna"
    (durata,) = user.find(marker=f"durata-gruppo-{latte}").elements
    assert durata.value == "7"
    durata.value = "90"
    user.find(marker=f"crea-gruppo-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    stato, group_id = await _gruppo_del_prodotto(fabbrica, latte)
    async with fabbrica() as session:
        gruppo = (
            await session.execute(select(ProductGroup).where(ProductGroup.id == group_id))
        ).scalar_one()
    assert stato == "rivisto"
    assert (gruppo.nome, gruppo.categoria, gruppo.unita_base) == (
        "Latte a lunga conservazione",
        "latte e panna",
        "L",
    )
    assert (gruppo.tipo_durata, gruppo.durata_tipica_giorni) == ("durata_stimata", 90)


async def test_un_gruppo_nuovo_senza_nome_non_si_crea_e_il_dialogo_dice_perche(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-gruppo-{latte}").click()
    (categoria,) = user.find(marker=f"categoria-gruppo-{latte}").elements
    categoria.value = "latte e panna"
    user.find(marker=f"crea-gruppo-{latte}").click()

    await user.should_see("Il nome del gruppo è obbligatorio.")
    assert _dialogo(user, f"dialogo-cambia-gruppo-{latte}").value is True
    assert (await _gruppo_del_prodotto(fabbrica, latte))[0] == "auto"


# Correggi nome, marca, formato e attributi (ticket 16).


def _campo(user: User, marker: str) -> Any:
    (campo,) = user.find(marker=marker).elements
    return campo


async def _prodotto_letto(fabbrica: Fabbrica, prodotto: uuid.UUID) -> Product:
    async with fabbrica() as session:
        return (await session.execute(select(Product).where(Product.id == prodotto))).scalar_one()


async def test_correggere_il_formato_dal_dialogo_toglie_il_prodotto_dalla_coda(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"correggi-{latte}").click()
    assert _dialogo(user, f"dialogo-correggi-{latte}").value is True
    # Il dialogo parte da ciò che ha proposto il modello.
    assert _campo(user, f"correggi-nome-{latte}").value == "Latte UHT"
    assert _campo(user, f"correggi-quantita-{latte}").value == "1,5"
    assert _campo(user, f"correggi-unita-{latte}").value == "l"
    _campo(user, f"correggi-marca-{latte}").value = "Bontà"
    _campo(user, f"correggi-quantita-{latte}").value = "1"
    user.find(marker=f"salva-correzione-{latte}").click()

    await user.should_not_see(marker=f"elemento-{latte}")
    letto = await _prodotto_letto(fabbrica, latte)
    assert (letto.stato, letto.dimensione_stimata, letto.marca) == ("rivisto", False, "Bontà")
    assert letto.dimensione_base == Decimal("1")
    # Senza spunta gli attributi restano da verificare.
    await user.should_see(marker=f"prodotto-da-completare-{latte}")


async def test_un_formato_incompatibile_col_gruppo_non_si_salva_e_la_pagina_dice_perche(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"correggi-{latte}").click()
    _campo(user, f"correggi-quantita-{latte}").value = "500"
    _campo(user, f"correggi-unita-{latte}").value = "g"
    user.find(marker=f"salva-correzione-{latte}").click()

    await user.should_see(
        "Il formato è in kg, ma il gruppo è in L: scegli un formato in L o cambia gruppo."
    )
    assert _dialogo(user, f"dialogo-correggi-{latte}").value is True
    letto = await _prodotto_letto(fabbrica, latte)
    assert (letto.stato, letto.dimensione_base, letto.unita_base) == ("auto", Decimal("1.5"), "L")


async def test_la_spunta_attributi_verificati_toglie_il_prodotto_da_quelli_da_verificare(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica, stato="rivisto", dimensione_stimata=False)
    await _entra(user)
    await user.open(PERCORSO)
    await user.should_see(marker=f"prodotto-da-completare-{latte}")

    user.find(marker=f"correggi-{latte}").click()
    assert _campo(user, f"correggi-attributi-{latte}").value == ["lattosio"]
    _campo(user, f"correggi-attributi-{latte}").value = ["glutine", "lattosio"]
    user.find(marker=f"attributi-verificati-{latte}").click()
    user.find(marker=f"salva-correzione-{latte}").click()

    await user.should_not_see(marker=f"prodotto-da-completare-{latte}")
    letto = await _prodotto_letto(fabbrica, latte)
    assert (letto.attributi, letto.attributi_verificati) == (["glutine", "lattosio"], True)


async def test_un_formato_stimato_resta_da_completare_dopo_lo_spostamento_e_si_conferma(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica)  # `auto`, formato stimato 1,5 L
    altro = await _gruppo(fabbrica, "latte fresco")
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"cambia-gruppo-{latte}").click()
    await user.should_see(marker=f"scegli-gruppo-{altro}")
    user.find(marker=f"scegli-gruppo-{altro}").click()
    user.find(marker=f"conferma-gruppo-{latte}").click()

    # Fuori dalla coda, ma il formato non è stato mostrato: resta stimato, da completare.
    await user.should_not_see(marker=f"elemento-{latte}")
    await user.should_see(marker=f"prodotto-da-completare-{latte}")
    await user.should_see("Formato stimato: 1,5 L")
    user.find(marker=f"conferma-formato-{latte}").click()

    await user.should_not_see(marker=f"conferma-formato-{latte}")
    letto = await _prodotto_letto(fabbrica, latte)
    assert (letto.stato, letto.dimensione_stimata, letto.group_id) == ("rivisto", False, altro)


# Rifiuta (ticket 17).


async def test_il_pulsante_di_rifiuto_toglie_l_abbinamento_dall_elenco(
    user: User, fabbrica: Fabbrica
) -> None:
    latte = await _prodotto(fabbrica, stato="rivisto")
    alias = await _alias(fabbrica, latte)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"rifiuta-{alias}").click()

    await user.should_not_see(marker=f"elemento-{alias}")
    assert await _prodotto_dell_alias(fabbrica, alias) == ("rifiutato", latte)
    # Il prodotto resta nel catalogo.
    assert (await _prodotto_letto(fabbrica, latte)).stato == "rivisto"


# Righe messe da parte ed «È un prodotto».


async def _messa_da_parte(
    fabbrica: Fabbrica,
    *,
    user_id: uuid.UUID = UID,
    testo: str = "SACCHETTI GELO",
    minuto: int = 5,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Uno scontrino Lidl con una riga messa da parte dal matching: (scontrino, riga). Un
    `minuto` diverso per ogni scontrino: la chiave naturale del `Receipt` è unica."""
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 24, 18, minuto),
                totale=Decimal("0.30"),
            )
            .returning(Receipt.id)
        )
        riga = await session.scalar(
            insert(ReceiptLine)
            .values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo,
                quantita=Decimal("2"),
                prezzo=Decimal("0.30"),
                non_prodotto=True,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
            .returning(ReceiptLine.id)
        )
    return receipt_id, riga


async def _riga_letta(fabbrica: Fabbrica, riga: uuid.UUID) -> tuple[bool, bool]:
    async with fabbrica() as session:
        letta = (
            await session.execute(
                select(ReceiptLine.non_prodotto, ReceiptLine.prodotto_forzato).where(
                    ReceiptLine.id == riga
                )
            )
        ).one()
    return letta.non_prodotto, letta.prodotto_forzato


async def test_le_righe_messe_da_parte_si_vedono_sotto_le_altre_sezioni(
    user: User, fabbrica: Fabbrica
) -> None:
    _, mia = await _messa_da_parte(fabbrica)
    altro = uuid.uuid4()
    await crea_profilo(fabbrica, altro)
    _, sua = await _messa_da_parte(fabbrica, user_id=altro, testo="SHOPPER")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="messe-da-parte")
    await user.should_see(marker=f"riga-messa-da-parte-{mia}")
    await user.should_see("«SACCHETTI GELO» · Lidl, 24/11/2026 18:05 · quantità 2 · 0,30 €")
    await user.should_see(marker=f"e-un-prodotto-{mia}")
    await user.should_not_see(marker=f"riga-messa-da-parte-{sua}")
    # Senza elementi in revisione la coda resta vuota: le righe messe da parte non ne fanno parte.
    await user.should_see(marker="revisione-vuota")


async def test_senza_righe_messe_da_parte_la_sezione_non_c_e(
    user: User, fabbrica: Fabbrica
) -> None:
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="revisione-vuota")
    await user.should_not_see(marker="messe-da-parte")


async def test_e_un_prodotto_toglie_la_riga_dalla_sezione_e_lo_dice(
    user: User, fabbrica: Fabbrica
) -> None:
    receipt_id, riga = await _messa_da_parte(fabbrica)
    _, altra = await _messa_da_parte(fabbrica, testo="SHOPPER", minuto=6)
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker=f"e-un-prodotto-{riga}").click()

    await user.should_see("Riga rimessa tra quelle da abbinare")
    await user.should_not_see(marker=f"riga-messa-da-parte-{riga}")
    await user.should_see(marker=f"riga-messa-da-parte-{altra}")
    assert await _riga_letta(fabbrica, riga) == (False, True)
    async with fabbrica() as session:
        payload = await session.scalar(select(Job.payload).where(Job.tipo == TIPO_MATCHING))
    assert payload == payload_matching(receipt_id, 1)


async def test_un_errore_del_database_al_clic_si_dice_e_la_riga_resta(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, riga = await _messa_da_parte(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    async def database_giu(*args: Any, **kwargs: Any) -> bool:
        raise OperationalError("UPDATE receipt_line", {}, OSError("giù"))

    # Per nome: dopo ogni test NiceGUI toglie da `sys.modules` i moduli delle pagine, quindi
    # quello che serve la pagina di questo test non è quello importato all'inizio del file.
    monkeypatch.setattr("spesometro_web.revisione.pagina.rimetti_da_abbinare", database_giu)

    user.find(marker=f"e-un-prodotto-{riga}").click()

    await user.should_see("Non è stato possibile rimettere la riga")
    await user.should_see(marker=f"riga-messa-da-parte-{riga}")
    assert await _riga_letta(fabbrica, riga) == (True, False)
