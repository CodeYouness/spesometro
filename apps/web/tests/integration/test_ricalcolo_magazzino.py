"""Il magazzino si ricalcola da solo dopo il `Job` di matching e dopo le azioni della revisione
(ticket 05 di magazzino-lista).

Postgres usa e getta, Storage finto, `ProviderFinto`: nessuna chiamata vera al modello. Il
matching parte da uno scontrino sintetico confermato (`con_sconto`); la revisione da gruppi,
prodotti, scontrini e alias sintetici inseriti come li lascia il matching, per l'utente del
login finto (`UID`). Gli aiuti di `packages/db` (`dati_magazzino`) non si importano: i test di
`apps` si raccolgono prima e il modulo non sarebbe ancora nel `sys.path`.
"""

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo
from spesometro_db.models import (
    InventoryItem,
    Product,
    ProductAlias,
    ProductGroup,
    Receipt,
    ReceiptLine,
)
from spesometro_web.ricalcolo import ricalcola_magazzino_dopo
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.salvataggio.conferma import Confermata, conferma_bozza
from spesometro_web.salvataggio.letture import job_di_estrazione
from spesometro_web.salvataggio.vista_bozza import scontrino_della_bozza
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"

type Fabbrica = async_sessionmaker[AsyncSession]


async def _gruppi_in_magazzino(fabbrica: Fabbrica) -> set[uuid.UUID]:
    async with fabbrica() as session:
        return set(
            await session.scalars(
                select(InventoryItem.group_id).where(InventoryItem.user_id == UID)
            )
        )


async def _nomi_in_magazzino(fabbrica: Fabbrica) -> set[str]:
    async with fabbrica() as session:
        return set(
            await session.scalars(
                select(ProductGroup.nome)
                .join(InventoryItem, InventoryItem.group_id == ProductGroup.id)
                .where(InventoryItem.user_id == UID)
            )
        )


# Dopo il `Job` di matching.


def _nuovo(riga: int, nome: str, gruppo: str, **prodotto: Any) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": gruppo, "tipo_durata": "durata_stimata"},
            **prodotto,
        },
        "confidenza": 0.9,
    }


# Le righe prodotto di `con_sconto` in ordine di testo grezzo: BANANE, LATTE PS UHT 1L, PASTA
# SPAGHETTI 500G, YOGURT BIANCO 2X125G. Il formato delle ultime tre lo legge la regex.
RISPOSTA_CON_SCONTO = {
    "righe": [
        _nuovo(
            1,
            "Banane",
            "banane",
            unita_di_vendita="peso_variabile",
            unita_base="kg",
            categoria="frutta",
        ),
        _nuovo(2, "Latte PS UHT", "latte ps", unita_base="L", categoria="latte e panna"),
        _nuovo(3, "Spaghetti", "pasta", unita_base="kg", categoria="pasta, riso e cereali"),
        _nuovo(4, "Yogurt", "yogurt", unita_base="kg", categoria="yogurt e dessert"),
    ]
}


async def _confermato(fabbrica: Fabbrica, storage: StorageFinto) -> None:
    """Lo scontrino sintetico caricato, estratto e confermato: il suo `Job` di matching è in
    coda."""
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "con_sconto.png").read_bytes(),
        content_type="image/png",
    )
    estrazione = ProviderFinto(
        [risposta_finta(json.loads((SINTETICI / "con_sconto.json").read_text()))]
    )
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=estrazione, orologio=lambda: ADESSO
    )
    assert await worker.passo() is True
    job = await job_di_estrazione(fabbrica, user_id=UID, job_id=job_id)
    assert job is not None
    esito = await conferma_bozza(
        fabbrica,
        storage,
        user_id=UID,
        job_id=job_id,
        scontrino=scontrino_della_bozza(job.risultato or {}),
        adesso=ADESSO,
    )
    assert isinstance(esito, Confermata)


async def test_dopo_il_job_di_matching_il_magazzino_ha_una_riga_per_ogni_gruppo_comprato(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await crea_profilo(fabbrica, UID)
    await _confermato(fabbrica, storage)
    assert await _gruppi_in_magazzino(fabbrica) == set()
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        provider_testo=ProviderFinto([risposta_finta(RISPOSTA_CON_SCONTO)]),
        orologio=lambda: ADESSO,
    )

    assert await worker.passo() is True

    assert await _nomi_in_magazzino(fabbrica) == {"banane", "latte ps", "pasta", "yogurt"}


# Dopo le azioni della revisione.

PERCORSO_REVISIONE = "/revisione"
GIORNO = datetime(2026, 11, 2, 9, 12)


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def _gruppo(fabbrica: Fabbrica, nome: str) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=UID,
                nome=nome,
                categoria="latte e panna",
                unita_base="L",
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
            .returning(ProductGroup.id)
        )


async def _prodotto(fabbrica: Fabbrica, group_id: uuid.UUID, **altri: Any) -> uuid.UUID:
    """Un prodotto `auto` da 1 L, come lo lascia il matching."""
    valori = {
        "user_id": UID,
        "nome": "Latte UHT 1 L",
        "group_id": group_id,
        "unita_di_vendita": "pezzo",
        "dimensione_originale_quantita": Decimal("1"),
        "dimensione_originale_unita": "L",
        "dimensione_base": Decimal("1"),
        "unita_base": "L",
        "fonte": "scontrino",
        "stato": "auto",
        "confidenza": Decimal("0.900"),
        **altri,
    }
    async with fabbrica() as session, session.begin():
        return await session.scalar(insert(Product).values(**valori).returning(Product.id))


async def _acquisto(fabbrica: Fabbrica, product_id: uuid.UUID, *, data_ora: datetime) -> None:
    """Uno scontrino Lidl con una riga «LATTE UHT» abbinata a `product_id`. Il totale cambia
    col giorno: la chiave naturale del `Receipt` resta unica."""
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(user_id=UID, catena="lidl", data_ora=data_ora, totale=Decimal(data_ora.day))
            .returning(Receipt.id)
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=UID,
                receipt_id=receipt_id,
                testo_grezzo="LATTE UHT",
                quantita=Decimal("1"),
                prezzo=Decimal("1.00"),
                product_id=product_id,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )


async def _latte_comprato(fabbrica: Fabbrica, **altri: Any) -> tuple[uuid.UUID, uuid.UUID]:
    """Il gruppo «latte» con un prodotto `auto` comprato una volta, e il magazzino già
    ricalcolato: (gruppo, prodotto)."""
    latte = await _gruppo(fabbrica, "latte")
    uht = await _prodotto(fabbrica, latte, **altri)
    await _acquisto(fabbrica, uht, data_ora=GIORNO)
    assert await ricalcola_magazzino_dopo(fabbrica, UID, date(2026, 11, 25)) is True
    assert await _gruppi_in_magazzino(fabbrica) == {latte}
    return latte, uht


async def test_dopo_cambia_gruppo_il_magazzino_passa_al_gruppo_nuovo(
    user: User, fabbrica: Fabbrica
) -> None:
    _, uht = await _latte_comprato(fabbrica)
    fresco = await _gruppo(fabbrica, "latte fresco")
    await _entra(user)
    await user.open(PERCORSO_REVISIONE)

    user.find(marker=f"cambia-gruppo-{uht}").click()
    await user.should_see(marker=f"scegli-gruppo-{fresco}")
    user.find(marker=f"scegli-gruppo-{fresco}").click()
    await user.should_see("Scelto: latte fresco")
    user.find(marker=f"conferma-gruppo-{uht}").click()

    await user.should_not_see(marker=f"elemento-{uht}")
    assert await _gruppi_in_magazzino(fabbrica) == {fresco}
    # Il ricalcolo usa il giorno dell'orologio dell'app (25/11): il latte del 2/11, 7 giorni,
    # è «probabilmente finito».
    async with fabbrica() as session:
        assert await session.scalar(
            select(InventoryItem.probabilmente_finito).where(InventoryItem.group_id == fresco)
        )


async def _alias(fabbrica: Fabbrica, product_id: uuid.UUID) -> uuid.UUID:
    """L'alias `auto` «LATTE UHT» di Lidl verso `product_id`, come lo lascia il matching."""
    async with fabbrica() as session, session.begin():
        return await session.scalar(
            insert(ProductAlias)
            .values(
                user_id=UID,
                testo_grezzo="LATTE UHT",
                testo_normalizzato="latte uht",
                catena="lidl",
                product_id=product_id,
                fonte="scontrino",
                stato="auto",
                confidenza=Decimal("0.600"),
            )
            .returning(ProductAlias.id)
        )


async def test_dopo_rifiuta_il_gruppo_rimasto_senza_righe_perde_la_sua_riga(
    user: User, fabbrica: Fabbrica
) -> None:
    _, uht = await _latte_comprato(fabbrica, stato="rivisto")
    alias = await _alias(fabbrica, uht)
    await _entra(user)
    await user.open(PERCORSO_REVISIONE)

    user.find(marker=f"rifiuta-{alias}").click()

    await user.should_not_see(marker=f"elemento-{alias}")
    assert await _gruppi_in_magazzino(fabbrica) == set()


async def _gruppo_del_prodotto(fabbrica: Fabbrica, product_id: uuid.UUID) -> uuid.UUID:
    async with fabbrica() as session:
        return await session.scalar(select(Product.group_id).where(Product.id == product_id))


async def test_dopo_lo_spostamento_in_un_gruppo_nuovo_il_magazzino_lo_segue(
    user: User, fabbrica: Fabbrica
) -> None:
    latte, uht = await _latte_comprato(fabbrica)
    await _entra(user)
    await user.open(PERCORSO_REVISIONE)

    user.find(marker=f"cambia-gruppo-{uht}").click()
    user.find(marker=f"nome-gruppo-{uht}").type("Latte a lunga conservazione")
    (categoria,) = user.find(marker=f"categoria-gruppo-{uht}").elements
    categoria.value = "latte e panna"
    user.find(marker=f"crea-gruppo-{uht}").click()

    await user.should_not_see(marker=f"elemento-{uht}")
    nuovo = await _gruppo_del_prodotto(fabbrica, uht)
    assert nuovo != latte
    assert await _gruppi_in_magazzino(fabbrica) == {nuovo}


async def _quantita_in_magazzino(fabbrica: Fabbrica, group_id: uuid.UUID) -> Decimal:
    async with fabbrica() as session:
        return await session.scalar(
            select(InventoryItem.quantita_ultimo_acquisto).where(InventoryItem.group_id == group_id)
        )


async def test_dopo_la_correzione_del_formato_il_magazzino_ha_la_quantita_nuova(
    user: User, fabbrica: Fabbrica
) -> None:
    latte, uht = await _latte_comprato(fabbrica)
    assert await _quantita_in_magazzino(fabbrica, latte) == Decimal("1")
    await _entra(user)
    await user.open(PERCORSO_REVISIONE)

    user.find(marker=f"correggi-{uht}").click()
    (quantita,) = user.find(marker=f"correggi-quantita-{uht}").elements
    quantita.value = "0,5"
    user.find(marker=f"salva-correzione-{uht}").click()

    await user.should_not_see(marker=f"elemento-{uht}")
    assert await _quantita_in_magazzino(fabbrica, latte) == Decimal("0.5")


async def test_dopo_cambia_prodotto_il_magazzino_passa_al_gruppo_del_prodotto_giusto(
    user: User, fabbrica: Fabbrica
) -> None:
    _, sbagliato = await _latte_comprato(fabbrica, stato="rivisto")
    alias = await _alias(fabbrica, sbagliato)
    fresco = await _gruppo(fabbrica, "latte fresco")
    giusto = await _prodotto(fabbrica, fresco, nome="Latte fresco 1 L", stato="rivisto")
    await _entra(user)
    await user.open(PERCORSO_REVISIONE)

    user.find(marker=f"cambia-prodotto-{alias}").click()
    await user.should_see(marker=f"scegli-prodotto-{giusto}")
    user.find(marker=f"scegli-prodotto-{giusto}").click()
    await user.should_see("Scelto: Latte fresco 1 L")
    user.find(marker=f"conferma-cambio-{alias}").click()

    await user.should_not_see(marker=f"elemento-{alias}")
    assert await _gruppi_in_magazzino(fabbrica) == {fresco}


async def _xmin_del_magazzino(fabbrica: Fabbrica) -> dict[uuid.UUID, str]:
    async with fabbrica() as session:
        righe = await session.execute(
            select(InventoryItem.group_id, literal_column("xmin::text")).where(
                InventoryItem.user_id == UID
            )
        )
        return {group_id: xmin for group_id, xmin in righe}


async def test_dopo_conferma_il_magazzino_non_si_ricalcola(user: User, fabbrica: Fabbrica) -> None:
    _, uht = await _latte_comprato(fabbrica)
    # Un secondo acquisto senza ricalcolo: un ricalcolo cambierebbe la riga del gruppo.
    await _acquisto(fabbrica, uht, data_ora=datetime(2026, 11, 9, 9, 12))
    prima = await _xmin_del_magazzino(fabbrica)
    await _entra(user)
    await user.open(PERCORSO_REVISIONE)

    user.find(marker=f"conferma-{uht}").click()

    await user.should_not_see(marker=f"elemento-{uht}")
    assert await _xmin_del_magazzino(fabbrica) == prima
