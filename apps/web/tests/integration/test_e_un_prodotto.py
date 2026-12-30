"""«È un prodotto»: la riga messa da parte torna da abbinare e il matching del suo scontrino si
accoda nella stessa transazione, mai un secondo `Job` se uno è già `pending` o `running`.

Postgres usa e getta, utente del login finto (`UID`) e un altro utente; il matching gira col
worker vero e un `ProviderFinto`. Dati sintetici.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda, crea_profilo
from spesometro_db.models import Job, Receipt, ReceiptLine
from spesometro_web.matching import TIPO_MATCHING, payload_matching
from spesometro_web.revisione import messe_da_parte
from spesometro_web.revisione.messe_da_parte import EsitoRimessa
from spesometro_web.salvataggio import crea_worker
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ALTRO = uuid.UUID("99999999-8888-7777-6666-555555555555")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

type Fabbrica = async_sessionmaker[AsyncSession]


async def _messa_da_parte(
    fabbrica: Fabbrica, *, user_id: uuid.UUID = UID, testo: str = "SACCHETTI GELO"
) -> tuple[uuid.UUID, uuid.UUID]:
    """Uno scontrino Lidl con una riga messa da parte: (scontrino, riga). Il profilo si crea se
    manca (senza il `user` di NiceGUI non lo crea la fixture)."""
    await crea_profilo(fabbrica, user_id)
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                data_ora=datetime(2026, 11, 24, 18, 5),
                catena="lidl",
                totale=Decimal("9.99"),
            )
            .returning(Receipt.id)
        )
        riga = await session.scalar(
            insert(ReceiptLine)
            .values(
                user_id=user_id,
                receipt_id=receipt_id,
                testo_grezzo=testo,
                quantita=Decimal("1"),
                prezzo=Decimal("1.00"),
                non_prodotto=True,
                fonte="scontrino",
                fonte_id=receipt_id,
            )
            .returning(ReceiptLine.id)
        )
    return receipt_id, riga


async def _jobs(fabbrica: Fabbrica) -> list[tuple[str, uuid.UUID, Any]]:
    """Stato, utente e payload dei `Job` di matching, in ordine di creazione."""
    async with fabbrica() as session:
        righe = await session.execute(
            select(Job.stato, Job.user_id, Job.payload)
            .where(Job.tipo == TIPO_MATCHING)
            .order_by(Job.creato_il)
        )
        return [tuple(r) for r in righe]


async def _riga(fabbrica: Fabbrica, riga: uuid.UUID) -> Any:
    async with fabbrica() as session:
        return (
            await session.execute(
                select(
                    ReceiptLine.product_id, ReceiptLine.non_prodotto, ReceiptLine.prodotto_forzato
                ).where(ReceiptLine.id == riga)
            )
        ).one()


async def test_e_un_prodotto_rimette_la_riga_e_accoda_il_matching_del_suo_scontrino(
    fabbrica: Fabbrica,
) -> None:
    receipt_id, riga = await _messa_da_parte(fabbrica)

    assert (
        await messe_da_parte.rimetti_da_abbinare(
            fabbrica, user_id=UID, receipt_line_id=riga, adesso=ADESSO
        )
        is EsitoRimessa.RIMESSA
    )

    assert tuple(await _riga(fabbrica, riga)) == (None, False, True)
    assert await _jobs(fabbrica) == [("pending", UID, payload_matching(receipt_id, 1))]


@pytest.mark.parametrize("stato", ["pending", "running"])
async def test_con_un_matching_gia_in_corso_non_si_accoda_un_secondo_job(
    fabbrica: Fabbrica, stato: str
) -> None:
    receipt_id, riga = await _messa_da_parte(fabbrica)
    job_id = await accoda(
        fabbrica, user_id=UID, tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, 1)
    )
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job_id).values(stato=stato))

    assert (
        await messe_da_parte.rimetti_da_abbinare(
            fabbrica, user_id=UID, receipt_line_id=riga, adesso=ADESSO
        )
        is EsitoRimessa.RIMESSA
    )

    assert tuple(await _riga(fabbrica, riga)) == (None, False, True)
    assert await _jobs(fabbrica) == [(stato, UID, payload_matching(receipt_id, 1))]


async def test_un_matching_fallito_non_impedisce_di_accodarne_uno_nuovo(
    fabbrica: Fabbrica,
) -> None:
    receipt_id, riga = await _messa_da_parte(fabbrica)
    job_id = await accoda(
        fabbrica, user_id=UID, tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, 1)
    )
    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job_id).values(stato="failed"))

    assert (
        await messe_da_parte.rimetti_da_abbinare(
            fabbrica, user_id=UID, receipt_line_id=riga, adesso=ADESSO
        )
        is EsitoRimessa.RIMESSA
    )

    assert [j[0] for j in await _jobs(fabbrica)] == ["failed", "pending"]


async def test_la_riga_di_un_altro_utente_non_si_tocca_e_non_si_accoda_nulla(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    await crea_profilo(fabbrica, ALTRO)
    _, sua = await _messa_da_parte(fabbrica, user_id=ALTRO)

    assert (
        await messe_da_parte.rimetti_da_abbinare(
            fabbrica, user_id=UID, receipt_line_id=sua, adesso=ADESSO
        )
        is EsitoRimessa.NON_DA_PARTE
    )

    assert tuple(await _riga(fabbrica, sua)) == (None, True, False)
    assert await _jobs(fabbrica) == []


async def test_un_errore_dopo_la_scrittura_non_lascia_ne_la_riga_rimessa_ne_il_job(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, riga = await _messa_da_parte(fabbrica)
    accoda_vera = messe_da_parte.accoda_matching

    async def accoda_poi_fallisce(*args: Any, **kwargs: Any) -> uuid.UUID:
        await accoda_vera(*args, **kwargs)
        raise RuntimeError("guasto dopo l'accodamento")

    monkeypatch.setattr(messe_da_parte, "accoda_matching", accoda_poi_fallisce)

    with pytest.raises(RuntimeError):
        await messe_da_parte.rimetti_da_abbinare(
            fabbrica, user_id=UID, receipt_line_id=riga, adesso=ADESSO
        )

    assert tuple(await _riga(fabbrica, riga)) == (None, True, False)
    assert await _jobs(fabbrica) == []


def _nuovo(nome: str) -> dict[str, Any]:
    return {
        "riga": 1,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": "pezzo",
            "categoria": "carta e monouso",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "non_deperibile"},
        },
        "confidenza": 0.9,
    }


async def test_il_worker_abbina_la_riga_rimessa_invece_di_rimetterla_da_parte(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    _, riga = await _messa_da_parte(fabbrica)
    await messe_da_parte.rimetti_da_abbinare(
        fabbrica, user_id=UID, receipt_line_id=riga, adesso=ADESSO
    )
    provider = ProviderFinto([risposta_finta({"righe": [_nuovo("Sacchetti per il ghiaccio")]})])
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        provider_testo=provider,
        orologio=lambda: ADESSO,
    )

    assert await worker.passo() is True

    letta = await _riga(fabbrica, riga)
    assert letta.product_id is not None
    assert (letta.non_prodotto, letta.prodotto_forzato) == (False, True)
    assert [j[0] for j in await _jobs(fabbrica)] == ["done"]


# Contatori della home: le righe messe da parte non contano; rimesse, sono da abbinare.


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


async def test_la_home_non_conta_le_righe_messe_da_parte_e_conta_quelle_rimesse(
    user: User, fabbrica: Fabbrica
) -> None:
    _, riga = await _messa_da_parte(fabbrica)
    await _entra(user)

    await user.should_see(content="Nessuna riga da abbinare", marker="righe-da-abbinare")
    await user.should_see(content="Nessun elemento in revisione", marker="elementi-in-revisione")

    await messe_da_parte.rimetti_da_abbinare(
        fabbrica, user_id=UID, receipt_line_id=riga, adesso=ADESSO
    )
    await user.open("/")

    await user.should_see(content="1 riga da abbinare", marker="righe-da-abbinare")
    await user.should_see(content="Nessun elemento in revisione", marker="elementi-in-revisione")
