"""La passata del catalogo comune dal worker (ADR 0039): una copia per utente, tetti, demo."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_core.guardrail import Motivo, Rifiutato
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import crea_profilo
from spesometro_db.models import Flyer, Offer
from spesometro_web import catalogo_comune
from spesometro_web.catalogo_comune import consegna_catalogo
from sqlalchemy import func, insert, select

from .conftest import Fabbrica


async def _utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


async def _volantino(fabbrica: Fabbrica, user_id: uuid.UUID, impronta: str) -> None:
    oggi, flyer_id = oggi_in_italia(), uuid.uuid4()
    validita = {"validita_da": oggi, "validita_a": oggi + timedelta(days=6)}
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Flyer).values(
                id=flyer_id,
                user_id=user_id,
                catena="lidl",
                tipo="settimanale",
                sha256=impronta,
                incluso=True,
                **validita,
            )
        )
        await session.execute(
            insert(Offer).values(
                user_id=user_id,
                flyer_id=flyer_id,
                pagina=1,
                testo_grezzo="Latte",
                prezzo_confezione=Decimal("1.29"),
                fonte="volantino",
                fonte_id=flyer_id,
                **validita,
            )
        )


async def test_una_copia_per_utente_e_chi_e_al_tetto_non_blocca_gli_altri(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogo, demo, *altri = [await _utente(fabbrica) for _ in range(5)]
    al_tetto = min(altri)  # il primo nell'ordine delle consegne
    for impronta in ("a", "b"):
        await _volantino(fabbrica, catalogo, impronta)

    async def verifica(_: object, *, user_id: uuid.UUID, **__: object) -> Rifiutato | None:
        return (
            Rifiutato(Motivo.TETTO_UTENTE, Decimal(1), 0, limite=Decimal(1))
            if user_id == al_tetto
            else None
        )

    monkeypatch.setattr(catalogo_comune, "verifica_ammissione", verifica)
    monkeypatch.setattr(catalogo_comune, "CONSEGNE_A_PASSATA", 2)

    async def passata() -> int:
        return await consegna_catalogo(
            fabbrica, catalogo_user_id=catalogo, demo_user_id=demo, adesso=datetime.now(UTC)
        )

    assert [await passata() for _ in range(3)] == [2, 2, 0]
    async with fabbrica() as session:
        righe = await session.execute(select(Flyer.user_id, func.count()).group_by(Flyer.user_id))
        copie = {u: n for u, n in righe}
    assert copie == {u: 2 for u in (catalogo, *altri) if u != al_tetto}
