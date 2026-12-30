"""Home: righe da abbinare, elementi in revisione e «riprova» (ticket 18).

Utente di test di NiceGUI, Postgres usa e getta. Scontrini, righe, catalogo e `Job` preparati
direttamente nel database per l'utente del login finto (`UID`) e per un altro utente. Dati
sintetici; il modello di testo è un `ProviderFinto`.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda, crea_profilo
from spesometro_db.models import Job, Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_web.matching import TIPO_MATCHING, payload_matching
from spesometro_web.matching.riprova import (
    EsitoRiprova,
    riprova_matching,
    stato_matching_home,
)
from spesometro_web.salvataggio import crea_worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ALTRO = uuid.UUID("99999999-8888-7777-6666-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)  # come in nicegui_main.py

type Fabbrica = async_sessionmaker[AsyncSession]


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def _scontrino(
    fabbrica: Fabbrica,
    *testi: str,
    user_id: uuid.UUID = UID,
    data_ora: datetime = datetime(2026, 11, 24, 18, 5),
) -> uuid.UUID:
    """Un `Receipt` Lidl con una riga da abbinare per ogni testo."""
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(user_id=user_id, data_ora=data_ora, catena="lidl", totale=Decimal("9.99"))
            .returning(Receipt.id)
        )
        for testo in testi:
            await session.execute(
                insert(ReceiptLine).values(
                    user_id=user_id,
                    receipt_id=receipt_id,
                    testo_grezzo=testo,
                    quantita=Decimal("1"),
                    prezzo=Decimal("1.00"),
                    fonte="scontrino",
                    fonte_id=receipt_id,
                )
            )
    return receipt_id


async def _riga(
    fabbrica: Fabbrica, receipt_id: uuid.UUID, user_id: uuid.UUID, **altri: Any
) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(ReceiptLine).values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo="ALTRA RIGA",
                quantita=Decimal("1"),
                prezzo=Decimal("1.00"),
                fonte="scontrino",
                fonte_id=receipt_id,
                **altri,
            )
        )


async def _prodotto_auto(fabbrica: Fabbrica, user_id: uuid.UUID = UID) -> uuid.UUID:
    """Un `Product` `auto` col suo gruppo e un alias `auto`: due elementi in revisione."""
    async with fabbrica() as session, session.begin():
        gruppo = await session.scalar(
            insert(ProductGroup)
            .values(
                user_id=user_id,
                nome="latte",
                categoria="latte e panna",
                unita_base="L",
                tipo_durata="durata_stimata",
                durata_tipica_giorni=7,
            )
            .returning(ProductGroup.id)
        )
        prodotto = await session.scalar(
            insert(Product)
            .values(
                user_id=user_id,
                nome="Latte UHT",
                group_id=gruppo,
                unita_di_vendita="pezzo",
                unita_base="L",
                fonte="scontrino",
                stato="auto",
                confidenza=Decimal("0.900"),
            )
            .returning(Product.id)
        )
        await session.execute(
            insert(ProductAlias).values(
                user_id=user_id,
                testo_grezzo="LATTE UHT",
                testo_normalizzato="latte uht",
                catena="lidl",
                product_id=prodotto,
                fonte="scontrino",
                stato="auto",
                confidenza=Decimal("0.600"),
            )
        )
    return prodotto


async def test_la_home_mostra_le_righe_da_abbinare_e_gli_elementi_in_revisione_dell_utente(
    user: User, fabbrica: Fabbrica
) -> None:
    await crea_profilo(fabbrica, ALTRO)
    prodotto = await _prodotto_auto(fabbrica)
    mio = await _scontrino(fabbrica, "PASTA SPAGHETTI", "BISCOTTI")
    # Non contano: una riga «non prodotto» e una già abbinata.
    await _riga(fabbrica, mio, UID, non_prodotto=True)
    await _riga(fabbrica, mio, UID, product_id=prodotto)
    # Né i dati dell'altro utente.
    await _prodotto_auto(fabbrica, ALTRO)
    await _scontrino(fabbrica, "MELE", "PERE", "UVA", user_id=ALTRO)
    await _entra(user)

    await user.should_see(content="2 righe da abbinare", marker="righe-da-abbinare")
    await user.should_see(content="2 elementi in revisione", marker="elementi-in-revisione")
    await user.should_see("Lidl, 24/11/2026 18:05: 2 righe da abbinare")
    assert len(user.find(marker="scontrino-da-abbinare").elements) == 1


async def test_senza_righe_da_abbinare_ne_elementi_in_revisione_la_home_mostra_zero(
    user: User, fabbrica: Fabbrica
) -> None:
    await _entra(user)

    await user.should_see(content="Nessuna riga da abbinare", marker="righe-da-abbinare")
    await user.should_see(content="Nessun elemento in revisione", marker="elementi-in-revisione")
    await user.should_not_see(marker="scontrino-da-abbinare")


async def _job_di_matching(
    fabbrica: Fabbrica, receipt_id: uuid.UUID, stato: str, *, user_id: uuid.UUID = UID
) -> uuid.UUID:
    job_id = await accoda(
        fabbrica, user_id=user_id, tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, 1)
    )
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job_id).values(stato=stato, tentativi=3))
    return job_id


async def _jobs_di_matching(fabbrica: Fabbrica) -> dict[uuid.UUID, tuple[str, uuid.UUID, Any]]:
    """Id del `Job` → stato, utente, payload."""
    async with fabbrica() as session:
        righe = (
            await session.execute(
                select(Job.id, Job.stato, Job.user_id, Job.payload).where(Job.tipo == TIPO_MATCHING)
            )
        ).all()
    return {r.id: (r.stato, r.user_id, r.payload) for r in righe}


async def test_riprova_accoda_un_job_nuovo_e_quello_fallito_resta_failed(
    user: User, fabbrica: Fabbrica
) -> None:
    receipt_id = await _scontrino(fabbrica, "PASTA SPAGHETTI", "BISCOTTI")
    fallito = await _job_di_matching(fabbrica, receipt_id, "failed")
    await _entra(user)
    await user.should_see(marker=f"matching-fallito-{receipt_id}")

    user.find(marker=f"riprova-{receipt_id}").click()

    await user.should_see(marker=f"matching-in-corso-{receipt_id}")
    await user.should_not_see(marker=f"matching-fallito-{receipt_id}")
    await user.should_not_see(marker=f"riprova-{receipt_id}")
    await user.should_see("Abbinamento rimesso in coda.")
    jobs = await _jobs_di_matching(fabbrica)
    nuovo = (jobs.keys() - {fallito}).pop()
    assert jobs == {
        fallito: ("failed", UID, payload_matching(receipt_id, 1)),
        nuovo: ("pending", UID, payload_matching(receipt_id, 2)),
    }


async def test_conta_solo_l_ultimo_matching_dello_scontrino_e_solo_quelli_dell_utente(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    await crea_profilo(fabbrica, ALTRO)
    mai_provato = await _scontrino(fabbrica, "MELE")
    fallito = await _scontrino(fabbrica, "PERE", data_ora=datetime(2026, 11, 23, 18, 5))
    await _job_di_matching(fabbrica, fallito, "done")
    await _job_di_matching(fabbrica, fallito, "failed")
    riuscito_dopo = await _scontrino(fabbrica, "UVA", data_ora=datetime(2026, 11, 22, 18, 5))
    await _job_di_matching(fabbrica, riuscito_dopo, "failed")
    await _job_di_matching(fabbrica, riuscito_dopo, "done")
    # Un `Job` `failed` di un altro utente con lo stesso `Receipt` nel payload non conta.
    await _job_di_matching(fabbrica, mai_provato, "failed", user_id=ALTRO)

    stato = await stato_matching_home(fabbrica, user_id=UID)

    assert {s.receipt_id: s.ultimo_matching_fallito for s in stato.scontrini} == {
        mai_provato: False,
        fallito: True,
        riuscito_dopo: False,
    }


async def test_con_un_job_di_matching_ancora_pending_la_riprova_non_ne_accoda_un_altro(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    receipt_id = await _scontrino(fabbrica, "PASTA SPAGHETTI")
    await _job_di_matching(fabbrica, receipt_id, "failed")

    primo = await riprova_matching(fabbrica, user_id=UID, receipt_id=receipt_id)
    secondo = await riprova_matching(fabbrica, user_id=UID, receipt_id=receipt_id)

    assert (primo, secondo) == (EsitoRiprova.ACCODATO, EsitoRiprova.GIA_IN_CORSO)
    stati = sorted(stato for stato, _, _ in (await _jobs_di_matching(fabbrica)).values())
    assert stati == ["failed", "pending"]


async def test_riprova_su_uno_scontrino_dell_altro_utente_non_accoda_nulla(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    await crea_profilo(fabbrica, ALTRO)
    suo = await _scontrino(fabbrica, "PASTA SPAGHETTI", user_id=ALTRO)
    await _job_di_matching(fabbrica, suo, "failed", user_id=ALTRO)

    esito = await riprova_matching(fabbrica, user_id=UID, receipt_id=suo)

    assert esito is EsitoRiprova.NON_TROVATO
    assert [stato for stato, _, _ in (await _jobs_di_matching(fabbrica)).values()] == ["failed"]


async def test_il_link_porta_alla_coda_di_revisione(user: User, fabbrica: Fabbrica) -> None:
    await _prodotto_auto(fabbrica)
    await _entra(user)

    user.find(marker="elementi-in-revisione").click()

    await user.should_see(marker="elenco-revisione")


def _nuovo(riga: int, nome: str, gruppo: str) -> dict[str, Any]:
    """Un prodotto nuovo proposto dal modello, con un gruppo nuovo."""
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": "kg",
            "categoria": "pasta, riso e cereali",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": gruppo, "tipo_durata": "non_deperibile"},
        },
        "confidenza": 0.9,
    }


async def test_dopo_la_riprova_un_passo_del_worker_abbina_le_righe_e_il_contatore_scende(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    receipt_id = await _scontrino(fabbrica, "PASTA SPAGHETTI", "PASTA PENNE")
    await _job_di_matching(fabbrica, receipt_id, "failed")
    await _entra(user)
    await user.should_see(content="2 righe da abbinare", marker="righe-da-abbinare")
    user.find(marker=f"riprova-{receipt_id}").click()
    await user.should_see(marker=f"matching-in-corso-{receipt_id}")
    # Le righe vanno al modello in ordine di testo grezzo: PENNE, poi SPAGHETTI.
    risposta = {"righe": [_nuovo(1, "Penne", "pasta"), _nuovo(2, "Spaghetti", "pasta")]}
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        provider_testo=ProviderFinto([risposta_finta(risposta)]),
        orologio=lambda: ADESSO,
    )

    assert await worker.passo() is True

    await user.open("/")
    await user.should_see(content="Nessuna riga da abbinare", marker="righe-da-abbinare")
    # Due prodotti, due alias, tutti `auto`: il gruppo non ha provenienza propria.
    await user.should_see(content="4 elementi in revisione", marker="elementi-in-revisione")
    await user.should_not_see(marker="scontrino-da-abbinare")
    stati = sorted(stato for stato, _, _ in (await _jobs_di_matching(fabbrica)).values())
    assert stati == ["done", "failed"]
