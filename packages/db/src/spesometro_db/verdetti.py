"""Verdetti delle offerte valide (ADR 0006, 0024; spec `verdetto-offerte`, ticket 03).

Legge le offerte valide, i prezzi pagati dalla vista `price_observation` (fonte scontrino, righe
senza sconto) per i loro gruppi e le carte fedeltà dell'utente, poi chiama le regole pure di
`spesometro_core.verdetto`. Il prezzo di riferimento si calcola alla lettura: il ricalcolo
notturno (ADR 0009) lo salverà quando esiste.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from spesometro_core import Catena, CondizioneOfferta, StatoProvenienza, UnitaBase
from spesometro_core.verdetto import (
    OffertaDaGiudicare,
    OffertaNelConfronto,
    Osservazione,
    Verdetto,
    piu_basse_tra_le_catene,
    prezzo_di_riferimento,
    serve_carta,
    verdetto,
)
from sqlalchemy import Boolean, Date, Numeric, Text, column, select, table
from sqlalchemy.dialects.postgresql import UUID

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.models import User
from spesometro_db.volantini import OffertaLetta, offerte_valide

# La vista come tabella in sola lettura: niente modello ORM (`alembic check` la ignora).
PRICE_OBSERVATION = table(
    "price_observation",
    column("user_id", UUID(as_uuid=True)),
    column("group_id", UUID(as_uuid=True)),
    column("data", Date),
    column("prezzo_unitario", Numeric),
    column("fonte", Text),
    column("promo", Boolean),
)


@dataclass(frozen=True, slots=True)
class OffertaConVerdetto:
    """Un'offerta valida con il suo verdetto (`None` se non è abbinata a un gruppo)."""

    offerta: OffertaLetta
    verdetto: Verdetto | None
    piu_bassa_tra_le_catene: bool


def _da_giudicare(offerta: OffertaLetta) -> OffertaDaGiudicare:
    return OffertaDaGiudicare(
        catena=Catena(offerta.catena),
        prezzo_unitario=offerta.prezzo_unitario,
        unita=None if offerta.unita is None else UnitaBase(offerta.unita),
        prezzo_confezione=offerta.prezzo_confezione,
        condizione=CondizioneOfferta(offerta.condizione),
        stato=StatoProvenienza(offerta.stato),
    )


def assegna_verdetti(
    offerte: Sequence[OffertaLetta],
    osservazioni: dict[uuid.UUID, list[Osservazione]],
    carte_fedelta: Iterable[Catena],
) -> list[OffertaConVerdetto]:
    """Il verdetto di ogni offerta, dato quanto letto dal database. Pura: testata senza DB."""
    carte = frozenset(carte_fedelta)
    riferimenti: dict[uuid.UUID, Decimal | None] = {
        g: prezzo_di_riferimento(o) for g, o in osservazioni.items()
    }
    confronto = [
        OffertaNelConfronto(
            chiave=o.id,
            group_id=o.group_id,
            catena=Catena(o.catena),
            prezzo_unitario=o.prezzo_unitario,
            unita=None if o.unita is None else UnitaBase(o.unita),
            serve_carta=serve_carta(_da_giudicare(o), carte),
        )
        for o in offerte
        if o.group_id is not None
    ]
    piu_basse = piu_basse_tra_le_catene(confronto)
    risultato = []
    for o in offerte:
        if o.group_id is None or o.unita_base_gruppo is None:
            risultato.append(OffertaConVerdetto(o, None, False))
            continue
        v = verdetto(
            _da_giudicare(o),
            unita_base_gruppo=UnitaBase(o.unita_base_gruppo),
            riferimento=riferimenti.get(o.group_id),
            carte_fedelta=carte,
        )
        risultato.append(OffertaConVerdetto(o, v, o.id in piu_basse))
    return risultato


async def offerte_con_verdetto(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, oggi: date
) -> list[OffertaConVerdetto]:
    """Le offerte valide `oggi` dell'utente, ognuna con il suo verdetto."""
    offerte = await offerte_valide(session_factory, user_id=user_id, oggi=oggi)
    gruppi = {o.group_id for o in offerte if o.group_id is not None}
    osservazioni: dict[uuid.UUID, list[Osservazione]] = {g: [] for g in gruppi}
    async with session_factory() as session:
        carte = await session.scalar(select(User.carte_fedelta).where(User.id == user_id))
        if gruppi:
            v = PRICE_OBSERVATION.c
            righe = await session.execute(
                select(v.group_id, v.data, v.prezzo_unitario).where(
                    v.user_id == user_id,
                    v.fonte == "scontrino",
                    v.promo.is_(False),
                    v.group_id.in_(gruppi),
                )
            )
            for group_id, giorno, prezzo in righe:
                osservazioni[group_id].append(Osservazione(giorno, prezzo))
    return assegna_verdetti(offerte, osservazioni, [Catena(c) for c in carte or []])
