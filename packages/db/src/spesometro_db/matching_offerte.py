"""Abbinamento delle `Offer` ai gruppi dell'utente (spec del salvataggio dei volantini; ADR 0023).

Le regole stanno in `spesometro_core.matching_offerte`; qui letture e scrittura. Due ingressi:
le offerte di un `Flyer` (`Job` `matching_volantino`, a fine estrazione) e le offerte ancora
valide dell'utente (`Job` `matching_offerte_valide`, quando nascono o cambiano gruppi).

Lavora sulle offerte senza gruppo. Un'offerta «non è questo» (stato `rifiutato`) resta
abbinabile a un gruppo **diverso**: il suo `gruppo_rifiutato_id` non è mai candidato e un nuovo
abbinamento la riporta ad `auto` (spec, «Non è questo»). Mai prodotti, gruppi o alias nuovi;
`product_id` solo dall'alias esatto.

Tre fasi, come il matching degli scontrini: lettura; chiamata al modello fuori da ogni
transazione; scrittura che tocca solo le offerte ancora senza gruppo e solo verso gruppi (e
prodotti) che esistono ancora. Rieseguire è sicuro. Gli errori del servizio del modello salgono
a chi chiama senza aver scritto nulla.
"""

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from spesometro_core import Catena, StatoProvenienza, UnitaBase
from spesometro_core.matching_modello import GruppoCandidato
from spesometro_core.matching_offerte import (
    VERSIONE_PROMPT_MATCHING_OFFERTE,
    CandidatoGruppo,
    EsitoPassoOfferta,
    NessunGruppo,
    OffertaDaDecidere,
    OffertaNonValida,
    PassoOfferta,
    SceltaGruppo,
    decidi_offerta,
    decidi_offerte,
    riduci_candidati_gruppi,
    testo_offerta,
    unita_compatibile,
    unita_dell_offerta,
)
from spesometro_core.provider.base import Provider
from sqlalchemy import ColumnElement, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.catalogo import _somiglianza, gruppi_dell_utente
from spesometro_db.models import Flyer, Offer, Product, ProductAlias, ProductGroup

type FabbricaSessioni = async_sessionmaker[AsyncSession]

CONFIDENZA_ALIAS = Decimal(1)


@dataclass(frozen=True, slots=True)
class OffertaDaAbbinare:
    id: uuid.UUID
    testo_grezzo: str
    marca: str | None
    catena: Catena
    unita: UnitaBase | None
    gruppo_rifiutato_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class _Abbinamento:
    offer_id: uuid.UUID
    group_id: uuid.UUID
    product_id: uuid.UUID | None
    confidenza: Decimal
    passo: PassoOfferta


@dataclass(slots=True)
class EsitoMatchingOfferte:
    """Conteggi del giro: offerte considerate, abbinate per passo, non mappate (di cui per
    unità incompatibile o risposta non valida del modello), costo e modello."""

    offerte: int = 0
    per_passo: Counter[PassoOfferta] = field(default_factory=Counter)
    non_mappate: int = 0
    unita_incompatibili: int = 0
    non_valide: int = 0
    modello: str | None = None
    versione_prompt: str = VERSIONE_PROMPT_MATCHING_OFFERTE
    costo_usd: Decimal = Decimal(0)
    tempo_s: float = 0.0

    @property
    def abbinate(self) -> int:
        return sum(self.per_passo.values())


def _da_abbinare(user_id: uuid.UUID) -> ColumnElement[bool]:
    return (Offer.user_id == user_id) & Offer.group_id.is_(None)


async def offerte_da_abbinare(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID | None = None,
    valide_il: date | None = None,
) -> list[OffertaDaAbbinare]:
    """Le offerte senza gruppo dell'utente: del `Flyer` (`flyer_id`) o con `validita_a` ≥
    `valide_il`. La catena viene dal `Flyer`."""
    filtro = _da_abbinare(user_id)
    if flyer_id is not None:
        filtro &= Offer.flyer_id == flyer_id
    if valide_il is not None:
        filtro &= Offer.validita_a >= valide_il
    righe = await session.execute(
        select(
            Offer.id,
            Offer.testo_grezzo,
            Offer.marca,
            Offer.unita,
            Offer.confezione_unita,
            Offer.gruppo_rifiutato_id,
            Flyer.catena,
        )
        .join(Flyer, (Flyer.user_id == Offer.user_id) & (Flyer.id == Offer.flyer_id))
        .where(filtro)
        .order_by(Offer.flyer_id, Offer.pagina, Offer.id)
    )
    return [
        OffertaDaAbbinare(
            id=r.id,
            testo_grezzo=r.testo_grezzo,
            marca=r.marca,
            catena=Catena(r.catena),
            unita=unita_dell_offerta(
                UnitaBase(r.unita) if r.unita else None,
                UnitaBase(r.confezione_unita) if r.confezione_unita else None,
            ),
            gruppo_rifiutato_id=r.gruppo_rifiutato_id,
        )
        for r in righe
    ]


@dataclass(frozen=True, slots=True)
class _AliasDiGruppo:
    product_id: uuid.UUID
    group_id: uuid.UUID
    catena: str
    rivisto: bool


async def _alias_esatti(
    session: AsyncSession, *, user_id: uuid.UUID, testi: set[str]
) -> dict[str, list[_AliasDiGruppo]]:
    """Gli alias non rifiutati dell'utente con quel `testo_normalizzato`, di prodotti con un
    gruppo, di qualunque catena."""
    if not testi:
        return {}
    righe = await session.execute(
        select(
            ProductAlias.testo_normalizzato,
            ProductAlias.product_id,
            Product.group_id,
            ProductAlias.catena,
            ProductAlias.stato,
        )
        .join(
            Product,
            (Product.user_id == ProductAlias.user_id) & (Product.id == ProductAlias.product_id),
        )
        .where(
            ProductAlias.user_id == user_id,
            ProductAlias.testo_normalizzato.in_(testi),
            ProductAlias.stato != StatoProvenienza.RIFIUTATO.value,
            Product.group_id.is_not(None),
        )
        .order_by(ProductAlias.id)
    )
    trovati: dict[str, list[_AliasDiGruppo]] = {}
    for r in righe:
        trovati.setdefault(r.testo_normalizzato, []).append(
            _AliasDiGruppo(
                r.product_id, r.group_id, r.catena, r.stato == StatoProvenienza.RIVISTO.value
            )
        )
    return trovati


def _alias_migliore(
    alias: list[_AliasDiGruppo], offerta: OffertaDaAbbinare
) -> _AliasDiGruppo | None:
    """Tra gli alias esatti del testo, escluso il gruppo rifiutato: prima la stessa catena,
    poi quelli rivisti; a parità il primo creato."""
    ammessi = [a for a in alias if a.group_id != offerta.gruppo_rifiutato_id]
    if not ammessi:
        return None
    return min(ammessi, key=lambda a: (a.catena != offerta.catena.value, not a.rivisto))


async def _candidati_simili(
    session: AsyncSession, *, user_id: uuid.UUID, testo: str
) -> list[CandidatoGruppo]:
    """I gruppi dell'utente simili al testo: dal `testo_normalizzato` degli alias non rifiutati
    (al gruppo del loro prodotto) e dal nome del gruppo. Scansione esatta (ADR 0010)."""
    da_alias = _somiglianza(ProductAlias.testo_normalizzato, testo)
    da_nome = _somiglianza(ProductGroup.nome, testo)
    trovati = union_all(
        select(Product.group_id.label("group_id"), da_alias.label("somiglianza"))
        .join(
            Product,
            (Product.user_id == ProductAlias.user_id) & (Product.id == ProductAlias.product_id),
        )
        .where(
            ProductAlias.user_id == user_id,
            ProductAlias.stato != StatoProvenienza.RIFIUTATO.value,
            Product.group_id.is_not(None),
            da_alias > 0,
        ),
        select(ProductGroup.id.label("group_id"), da_nome.label("somiglianza")).where(
            ProductGroup.user_id == user_id, da_nome > 0
        ),
    ).subquery()
    righe = await session.execute(select(trovati.c.group_id, trovati.c.somiglianza))
    return [CandidatoGruppo.da_trigrammi(r.group_id, r.somiglianza) for r in righe]


@dataclass(slots=True)
class _Lettura:
    abbinamenti: list[_Abbinamento] = field(default_factory=list)
    zona_grigia: list[tuple[OffertaDaAbbinare, OffertaDaDecidere]] = field(default_factory=list)


async def _leggi(
    session: AsyncSession,
    offerte: list[OffertaDaAbbinare],
    *,
    user_id: uuid.UUID,
    esito: EsitoMatchingOfferte,
) -> _Lettura:
    gruppi = {g.id: g for g in await gruppi_dell_utente(session, user_id=user_id)}
    testi = {o.id: testo_offerta(o.testo_grezzo, o.marca, o.catena) for o in offerte}
    alias = await _alias_esatti(session, user_id=user_id, testi=set(testi.values()))
    lettura = _Lettura()
    for offerta in offerte:
        testo = testi[offerta.id]
        trovato = _alias_migliore(alias.get(testo, []), offerta)
        if trovato is not None:
            gruppo = gruppi.get(trovato.group_id)
            if gruppo is not None and unita_compatibile(offerta.unita, gruppo.unita_base):
                lettura.abbinamenti.append(
                    _Abbinamento(
                        offerta.id,
                        gruppo.id,
                        trovato.product_id,
                        CONFIDENZA_ALIAS,
                        PassoOfferta.ALIAS,
                    )
                )
                continue
        simili = await _candidati_simili(session, user_id=user_id, testo=testo)
        ammessi = [
            g.id
            for g in gruppi.values()
            if g.id != offerta.gruppo_rifiutato_id
            and unita_compatibile(offerta.unita, g.unita_base)
        ]
        candidati = riduci_candidati_gruppi(simili, ammessi=ammessi)
        decisione = decidi_offerta(candidati)
        match decisione.esito:
            case EsitoPassoOfferta.TRIGRAMMI:
                assert decisione.group_id is not None and decisione.confidenza is not None
                lettura.abbinamenti.append(
                    _Abbinamento(
                        offerta.id,
                        decisione.group_id,
                        None,
                        decisione.confidenza,
                        PassoOfferta.TRIGRAMMI,
                    )
                )
            case EsitoPassoOfferta.MODELLO:
                lettura.zona_grigia.append(
                    (
                        offerta,
                        OffertaDaDecidere(
                            offerta.testo_grezzo,
                            offerta.marca,
                            testo,
                            tuple(gruppi[c.group_id] for c in candidati),
                        ),
                    )
                )
            case EsitoPassoOfferta.NON_MAPPATA:
                esito.non_mappate += 1
                if _solo_per_unita(simili, offerta, gruppi, trovato_alias=trovato is not None):
                    esito.unita_incompatibili += 1
    return lettura


def _solo_per_unita(
    simili: list[CandidatoGruppo],
    offerta: OffertaDaAbbinare,
    gruppi: dict[uuid.UUID, GruppoCandidato],
    *,
    trovato_alias: bool,
) -> bool:
    """L'offerta sarebbe stata abbinabile (alias esatto o candidato sopra la soglia bassa) se
    non fosse per l'unità: il caso che il `risultato` conta a parte (spec, «Unità diverse»)."""
    if trovato_alias:
        return True
    senza_unita = riduci_candidati_gruppi(
        simili, ammessi=[g for g in gruppi if g != offerta.gruppo_rifiutato_id]
    )
    return decidi_offerta(senza_unita).esito is not EsitoPassoOfferta.NON_MAPPATA


async def abbina_offerte(
    session_factory: FabbricaSessioni,
    provider: Provider | None,
    *,
    user_id: uuid.UUID,
    flyer_id: uuid.UUID | None = None,
    valide_il: date | None = None,
) -> EsitoMatchingOfferte:
    """Abbina le offerte senza gruppo del `Flyer` (`flyer_id`) o valide il giorno `valide_il`.

    Il modello di testo (`provider`) si chiama solo se c'è almeno un'offerta in zona grigia;
    senza provider quelle offerte restano non mappate.
    """
    esito = EsitoMatchingOfferte()
    async with session_factory() as session:
        offerte = await offerte_da_abbinare(
            session, user_id=user_id, flyer_id=flyer_id, valide_il=valide_il
        )
        esito.offerte = len(offerte)
        lettura = await _leggi(session, offerte, user_id=user_id, esito=esito)

    abbinamenti = list(lettura.abbinamenti)
    if lettura.zona_grigia and provider is not None:
        dal_modello = await decidi_offerte(provider, [d for _, d in lettura.zona_grigia])
        esito.modello = dal_modello.modello
        esito.costo_usd = dal_modello.costo_usd
        esito.tempo_s = dal_modello.tempo_s
        for (offerta, _), decisione in zip(lettura.zona_grigia, dal_modello.decisioni, strict=True):
            match decisione:
                case SceltaGruppo(group_id, confidenza):
                    abbinamenti.append(
                        _Abbinamento(offerta.id, group_id, None, confidenza, PassoOfferta.MODELLO)
                    )
                case NessunGruppo():
                    esito.non_mappate += 1
                case OffertaNonValida():
                    esito.non_mappate += 1
                    esito.non_valide += 1
    else:
        esito.non_mappate += len(lettura.zona_grigia)

    scritti = await _scrivi(session_factory, abbinamenti, user_id=user_id)
    for abbinamento in abbinamenti:
        if abbinamento.offer_id in scritti:
            esito.per_passo[abbinamento.passo] += 1
        else:
            esito.non_mappate += 1
    return esito


async def _scrivi(
    session_factory: FabbricaSessioni, abbinamenti: list[_Abbinamento], *, user_id: uuid.UUID
) -> set[uuid.UUID]:
    """Scrive gli abbinamenti sulle offerte ancora senza gruppo, verso gruppi e prodotti che
    esistono ancora e mai verso il gruppo rifiutato; restituisce le offerte scritte."""
    scritti: set[uuid.UUID] = set()
    if not abbinamenti:
        return scritti
    async with session_factory() as session, session.begin():
        for a in abbinamenti:
            condizioni = [
                _da_abbinare(user_id),
                Offer.id == a.offer_id,
                Offer.gruppo_rifiutato_id.is_distinct_from(a.group_id),
                select(ProductGroup.id)
                .where(ProductGroup.user_id == user_id, ProductGroup.id == a.group_id)
                .exists(),
            ]
            if a.product_id is not None:
                condizioni.append(
                    select(Product.id)
                    .where(
                        Product.user_id == user_id,
                        Product.id == a.product_id,
                        Product.group_id == a.group_id,
                    )
                    .exists()
                )
            riga = await session.execute(
                update(Offer)
                .where(*condizioni)
                .values(
                    group_id=a.group_id,
                    product_id=a.product_id,
                    confidenza=a.confidenza,
                    stato=StatoProvenienza.AUTO.value,
                )
                .returning(Offer.id)
            )
            if riga.scalar_one_or_none() is not None:
                scritti.add(a.offer_id)
    return scritti
