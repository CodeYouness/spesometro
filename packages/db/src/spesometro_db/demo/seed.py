"""Ripristino dell'account demo: cancella i suoi dati e riscrive lo scenario (ADR 0028).

In una transazione: le righe del checkpointer LangGraph delle sue liste, la riga `app_user`
(il `ON DELETE CASCADE` toglie tutto il resto, ADR 0014 punto 15), poi profilo, preferenze,
esclusioni, catalogo, scontrini e volantini dello scenario, infine il ricalcolo del magazzino.
Gli abbinamenti di `ALIAS_IN_REVISIONE` restano `auto`: la coda di revisione ha 4 elementi.
Nessun `Job`, nessun modello, nessun accesso a Supabase Auth. Lo stesso `oggi` dà lo stesso
contenuto: gli id dello scenario sono stabili.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from spesometro_core import Fonte, StatoProvenienza, TipoVolantino
from spesometro_core.magazzino import da_comprare
from sqlalchemy import exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_db.demo.scenario import Scenario, scenario
from spesometro_db.eliminazione import cancella_conto_in_sessione
from spesometro_db.guardrail import TIPO_ESTRAZIONE_SCONTRINO, TIPO_PREPARAZIONE_VOLANTINO
from spesometro_db.magazzino import ricalcola_magazzino, voci_magazzino
from spesometro_db.models import (
    Exclusion,
    Flyer,
    Job,
    McpCollegamento,
    Offer,
    Product,
    ProductAlias,
    ProductGroup,
    Receipt,
    ReceiptLine,
    SessioneAccesso,
    User,
)

_RIVISTO = StatoProvenienza.RIVISTO.value
_CERTO = Decimal(1)


# Gruppi fuori dallo scenario tollerati prima di rifiutare: qualche scontrino caricato dal vivo
# sulla demo ne crea pochi; un account vero ne ha decine (incidente del 9/12: `.env` con l'UUID
# sbagliato al posto di quello della demo).
MASSIMO_GRUPPI_ESTRANEI = 10


class NonSembraLaDemo(Exception):
    """L'utente ha troppi gruppi che non vengono dallo scenario: non lo si cancella."""

    def __init__(self, estranei: int) -> None:
        super().__init__(estranei)
        self.estranei = estranei


class CaricamentiDaConfermare(Exception):
    """L'utente ha caricato scontrini o volantini: si cancellano solo ripetendone il numero."""

    def __init__(self, caricamenti: int) -> None:
        super().__init__(caricamenti)
        self.caricamenti = caricamenti


class HaCollegamenti(Exception):
    """L'utente ha collegato un assistente: la demo non può farlo, quindi non è la demo."""


@dataclass(frozen=True, slots=True)
class Riepilogo:
    """Conteggi da stampare: nessun dato sensibile."""

    gruppi: int
    scontrini: int
    righe: int
    offerte: int
    da_comprare: int


async def _riscrivi(session: AsyncSession, user_id: uuid.UUID, s: Scenario) -> None:
    """Lo scenario al posto dei dati del conto. Le sessioni aperte e lo stato del conto restano:
    un ripristino non fa uscire chi sta guardando la demo, né la sblocca."""
    sessioni = [
        dict(r)
        for r in (
            await session.execute(
                select(SessioneAccesso.__table__).where(SessioneAccesso.user_id == user_id)
            )
        ).mappings()
    ]
    bloccato_il = await session.scalar(select(User.bloccato_il).where(User.id == user_id))
    await cancella_conto_in_sessione(session, user_id)
    await scrivi_scenario(session, user_id, s)
    if sessioni:
        await session.execute(insert(SessioneAccesso), sessioni)
    if bloccato_il is not None:
        await session.execute(
            update(User).where(User.id == user_id).values(bloccato_il=bloccato_il)
        )


async def scrivi_scenario(session: AsyncSession, user_id: uuid.UUID, s: Scenario) -> None:
    """Scrive `s` per un utente nuovo `user_id`, nella transazione di chi chiama. Nessuna
    guardia: la usano la demo (dopo il controllo di `DEMO_USER_ID`) e il simulatore dell'eval,
    sul suo database usa e getta (ADR 0033)."""
    p = s.preferenze
    await session.execute(
        insert(User).values(
            id=user_id,
            carte_fedelta=[c.value for c in p.carte_fedelta],
            catena_abituale=None if p.catena_abituale is None else p.catena_abituale.value,
            insegna_coop=p.insegna_coop,
            risparmio_minimo_per_negozio=p.risparmio_minimo_per_negozio,
            max_negozi=p.max_negozi,
            scorta_sconto_minimo=p.scorta_sconto_minimo,
            scorta_budget=p.scorta_budget,
        )
    )
    righe_tabelle: list[tuple[type, list[dict[str, object]]]] = [
        (
            Exclusion,
            [
                {"user_id": user_id, "attributo": e.attributo.value, "tipo": e.tipo.value}
                for e in s.esclusioni
            ],
        ),
        (
            ProductGroup,
            [
                {
                    "id": g.id,
                    "user_id": user_id,
                    "nome": g.nome,
                    "categoria": g.categoria.value,
                    "unita_base": g.unita_base.value,
                    "formato_riferimento": g.formato_riferimento,
                    "tipo_durata": g.tipo_durata.value,
                    "durata_tipica_giorni": g.durata_tipica_giorni,
                }
                for g in s.gruppi
            ],
        ),
        (
            Product,
            [
                {
                    "id": pr.id,
                    "user_id": user_id,
                    "nome": pr.nome,
                    "marca": None,
                    "group_id": pr.group_id,
                    "unita_di_vendita": pr.unita_di_vendita.value,
                    "dimensione_originale_quantita": pr.dimensione_originale_quantita,
                    "dimensione_originale_unita": pr.dimensione_originale_unita,
                    "dimensione_base": pr.dimensione_base,
                    "unita_base": pr.unita_base.value,
                    "attributi": [a.value for a in pr.attributi],
                    "attributi_verificati": pr.attributi_verificati,
                    "dimensione_stimata": pr.dimensione_stimata,
                    "fonte": Fonte.REGOLA.value,
                    "confidenza": _CERTO,
                    "stato": _RIVISTO,
                }
                for pr in s.prodotti
            ],
        ),
        (
            ProductAlias,
            [
                {
                    "id": a.id,
                    "user_id": user_id,
                    "testo_grezzo": a.testo_grezzo,
                    "testo_normalizzato": a.testo_normalizzato,
                    "catena": a.catena.value,
                    "product_id": a.product_id,
                    **(
                        {"fonte": Fonte.REGOLA.value, "confidenza": _CERTO, "stato": _RIVISTO}
                        if a.confidenza is None
                        else {
                            "fonte": Fonte.SCONTRINO.value,
                            "confidenza": a.confidenza,
                            "stato": StatoProvenienza.AUTO.value,
                        }
                    ),
                }
                for a in s.alias
            ],
        ),
        (
            Receipt,
            [
                {
                    "id": sc.id,
                    "user_id": user_id,
                    "data_ora": sc.data_ora,
                    "catena": sc.catena.value,
                    "totale": sc.totale,
                }
                for sc in s.scontrini
            ],
        ),
        (
            ReceiptLine,
            [
                {
                    "id": r.id,
                    "user_id": user_id,
                    "receipt_id": sc.id,
                    "testo_grezzo": r.testo_grezzo,
                    "quantita": r.quantita,
                    "prezzo": r.prezzo,
                    "sconto": r.sconto,
                    "product_id": r.product_id,
                    "fonte": Fonte.SCONTRINO.value,
                    "fonte_id": sc.id,
                    "confidenza": _CERTO,
                    "stato": _RIVISTO,
                }
                for sc in s.scontrini
                for r in sc.righe
            ],
        ),
        (
            Flyer,
            [
                {
                    "id": v.id,
                    "user_id": user_id,
                    "catena": v.catena.value,
                    "insegna": v.insegna,
                    "validita_da": v.validita_da,
                    "validita_a": v.validita_a,
                    "tipo": TipoVolantino.SETTIMANALE.value,
                    "numero_pagine": 1,
                    "url_origine": None,
                    "sha256": v.sha256,
                }
                for v in s.volantini
            ],
        ),
        (
            Offer,
            [
                {
                    "id": o.id,
                    "user_id": user_id,
                    "flyer_id": v.id,
                    "pagina": 1,
                    "testo_grezzo": o.testo_grezzo,
                    "product_id": o.product_id,
                    "group_id": o.group_id,
                    "prezzo_confezione": o.prezzo_confezione,
                    "prezzo_unitario": o.prezzo_unitario,
                    "unita": None if o.unita is None else o.unita.value,
                    "prezzo_barrato": o.prezzo_barrato,
                    "sconto_dichiarato": o.sconto_dichiarato,
                    "validita_da": v.validita_da,
                    "validita_a": v.validita_a,
                    "condizione": o.condizione.value,
                    "quantita_minima": o.quantita_minima,
                    "limite_pezzi": o.limite_pezzi,
                    "confezione_quantita": o.confezione_quantita,
                    "confezione_unita": (
                        None if o.confezione_unita is None else o.confezione_unita.value
                    ),
                    "fonte": Fonte.VOLANTINO.value,
                    "fonte_id": v.id,
                    "confidenza": _CERTO,
                    "stato": _RIVISTO,
                }
                for v in s.volantini
                for o in v.offerte
            ],
        ),
    ]
    for modello, righe in righe_tabelle:
        if righe:
            await session.execute(insert(modello), righe)


async def ripristina_demo(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: uuid.UUID,
    oggi: date,
    estranei_confermati: int | None = None,
    caricamenti_confermati: int | None = None,
) -> Riepilogo:
    """Cancella i dati di `user_id` e riscrive lo scenario di `oggi`, in una transazione, poi
    ricalcola il magazzino nella stessa transazione. Chi chiama ha già controllato che
    `user_id` sia l'account demo (`DEMO_USER_ID`). Se l'utente ha più di
    `MASSIMO_GRUPPI_ESTRANEI` gruppi fuori dallo scenario solleva `NonSembraLaDemo` senza
    scrivere nulla: protegge un account vero da un `DEMO_USER_ID` sbagliato. La guardia cede
    solo se `estranei_confermati` è il numero esatto di gruppi estranei contato qui: chi lancia
    il comando l'ha letto nel rifiuto precedente e lo ripete (demo usata da più persone).
    Lo stesso per i caricamenti con `caricamenti_confermati` (`CaricamentiDaConfermare`); un
    collegamento MCP invece ferma sempre (`HaCollegamenti`)."""
    s = scenario(oggi)
    async with session_factory() as session, session.begin():
        estranei = await session.scalar(
            select(func.count())
            .select_from(ProductGroup)
            .where(
                ProductGroup.user_id == user_id,
                ProductGroup.id.not_in([g.id for g in s.gruppi]),
            )
        )
        estranei = estranei or 0
        if estranei > MASSIMO_GRUPPI_ESTRANEI and estranei != estranei_confermati:
            raise NonSembraLaDemo(estranei)
        if await session.scalar(select(exists().where(McpCollegamento.user_id == user_id))):
            raise HaCollegamenti
        caricamenti = await session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.user_id == user_id,
                Job.tipo.in_([TIPO_ESTRAZIONE_SCONTRINO, TIPO_PREPARAZIONE_VOLANTINO]),
            )
        )
        if caricamenti and caricamenti != caricamenti_confermati:
            raise CaricamentiDaConfermare(caricamenti)
        await _riscrivi(session, user_id, s)
        await ricalcola_magazzino(session, user_id=user_id, oggi=oggi)
    async with session_factory() as session:
        voci = await voci_magazzino(session, user_id=user_id)
        offerte = await session.scalar(
            select(func.count()).select_from(Offer).where(Offer.user_id == user_id)
        )
    return Riepilogo(
        gruppi=len(s.gruppi),
        scontrini=len(s.scontrini),
        righe=sum(len(sc.righe) for sc in s.scontrini),
        offerte=offerte or 0,
        da_comprare=sum(
            1 for v in voci if da_comprare(v.stima, v.tipo_durata, oggi=oggi) is not None
        ),
    )
