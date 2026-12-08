"""Corsa del simulatore (eval finale, ticket 04): le famiglie simulate sul Postgres usa e getta.

Sul server locale (`EVAL_DATABASE_URL`, come matching e chat) si crea un database `sim_<id>`,
lo si migra, si scrive ogni famiglia come un utente con lo scrittore della demo e si leggono
magazzino, verdetti e lista con le funzioni della produzione: `ricalcola_magazzino`,
`voci_magazzino` e `scorta`; `offerte_con_verdetto`; `leggi_dati_per_la_lista`,
`catena_abituale`, `ottimizza` e `aggiungi_scorta_extra` (senza il grafo LangGraph: si misura
la proposta, non l'approvazione). Alla fine il database si elimina. Nessun modello, nessuna
rete: costo zero.
"""

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel
from spesometro_core import Catena
from spesometro_core.lista import aggiungi_scorta_extra, catena_abituale, ottimizza
from spesometro_core.magazzino import scorta
from spesometro_db import create_engine, create_session_factory
from spesometro_db.demo.seed import scrivi_scenario
from spesometro_db.lista import leggi_dati_per_la_lista
from spesometro_db.magazzino import ricalcola_magazzino, voci_magazzino
from spesometro_db.verdetti import offerte_con_verdetto
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_eval.rigioco_matching import migra, sul_server
from spesometro_eval.simulatore import Famiglia, famiglie

NOME_PREDIZIONE = "simulatore.json"
SOGLIE_DI_VIAGGIO = (Decimal(5), Decimal(0))

type Fabbrica = async_sessionmaker[AsyncSession]


class VoceLetta(BaseModel):
    group_id: uuid.UUID
    livello: int
    stato: str
    fine_stimata: date | None


class VerdettoLetto(BaseModel):
    offer_id: uuid.UUID
    etichetta: str | None  # None: offerta non abbinata
    scarto: Decimal | None
    riferimento: Decimal | None


class RigaLetta(BaseModel):
    group_id: uuid.UUID
    quantita: Decimal
    catena: Catena
    costo: Decimal | None
    scorta_extra: Decimal


class PropostaLetta(BaseModel):
    soglia: Decimal
    abituale: Catena
    catene: list[Catena]
    righe: list[RigaLetta]
    risparmio: Decimal


class EsitoFamiglia(BaseModel):
    indice: int
    magazzino: list[VoceLetta]
    verdetti: list[VerdettoLetto]
    proposte: list[PropostaLetta]


class PredizioneSimulatore(BaseModel):
    seme: int
    famiglie: int
    oggi: date
    esiti: list[EsitoFamiglia]


async def leggi_famiglia(session_factory: Fabbrica, f: Famiglia) -> EsitoFamiglia:
    """Scrive la famiglia per un utente nuovo e legge quello che l'app ne direbbe `oggi`."""
    oggi = f.scenario.oggi
    user_id = uuid.uuid4()
    async with session_factory() as session, session.begin():
        await scrivi_scenario(session, user_id, f.scenario)
        await ricalcola_magazzino(session, user_id=user_id, oggi=oggi)
    async with session_factory() as session:
        voci = await voci_magazzino(session, user_id=user_id)
    magazzino = []
    for v in voci:
        s = scorta(v.stima, v.tipo_durata, oggi=oggi)
        magazzino.append(
            VoceLetta(
                group_id=v.group_id,
                livello=v.stima.livello,
                stato=s.stato.value,
                fine_stimata=s.fine_stimata,
            )
        )
    verdetti = [
        VerdettoLetto(
            offer_id=o.offerta.id,
            etichetta=None if o.verdetto is None else o.verdetto.etichetta.value,
            scarto=None if o.verdetto is None else o.verdetto.scarto,
            riferimento=None if o.verdetto is None else o.verdetto.prezzo_di_riferimento,
        )
        for o in await offerte_con_verdetto(session_factory, user_id=user_id, oggi=oggi)
    ]
    dati = await leggi_dati_per_la_lista(session_factory, user_id=user_id, voci=voci, oggi=oggi)
    p = dati.preferenze
    abituale = catena_abituale(p.catena_abituale, dati.giorni_di_spesa, oggi=oggi)
    proposte = []
    if abituale is not None and any(g.quantita > 0 for g in dati.gruppi):
        regole = {"carte_fedelta": p.carte_fedelta, "esclusioni": p.esclusioni}
        for soglia in SOGLIE_DI_VIAGGIO:
            proposta = ottimizza(
                dati.gruppi,
                abituale=abituale,
                risparmio_minimo=soglia,
                max_negozi=p.max_negozi,
                **regole,
            )
            proposta = aggiungi_scorta_extra(
                proposta,
                dati.gruppi,
                sconto_minimo=p.scorta_sconto_minimo,
                budget=p.scorta_budget,
                risparmio_minimo=soglia,
                **regole,
            )
            proposte.append(
                PropostaLetta(
                    soglia=soglia,
                    abituale=proposta.abituale.catena,
                    catene=list(proposta.catene),
                    righe=[
                        RigaLetta(
                            group_id=r.group_id,
                            quantita=r.quantita,
                            catena=r.catena,
                            costo=r.costo,
                            scorta_extra=r.scorta_extra,
                        )
                        for r in proposta.righe
                    ],
                    risparmio=proposta.risparmio,
                )
            )
    return EsitoFamiglia(indice=f.indice, magazzino=magazzino, verdetti=verdetti, proposte=proposte)


async def corri(
    session_factory: Fabbrica, *, seme: int, n: int, oggi: date
) -> PredizioneSimulatore:
    esiti = [await leggi_famiglia(session_factory, f) for f in famiglie(seme, n, oggi)]
    return PredizioneSimulatore(seme=seme, famiglie=n, oggi=oggi, esiti=esiti)


def corri_su_database_nuovo(
    url_server: str, *, seme: int, n: int, oggi: date
) -> PredizioneSimulatore:
    """Database `sim_<id>` nuovo sul server di `url_server`, migrato, eliminato alla fine."""
    nome = f"sim_{uuid.uuid4().hex[:12]}"
    url = make_url(url_server).set(database=nome).render_as_string(hide_password=False)
    sul_server(url_server, f'CREATE DATABASE "{nome}"')
    try:
        migra(url)
        return asyncio.run(_corri_su(url, seme=seme, n=n, oggi=oggi))
    finally:
        sul_server(url_server, f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)')


async def _corri_su(url: str, *, seme: int, n: int, oggi: date) -> PredizioneSimulatore:
    engine = create_engine(url, pool_size=2)
    try:
        return await corri(create_session_factory(engine), seme=seme, n=n, oggi=oggi)
    finally:
        await engine.dispose()


def scrivi_predizione(cartella: Path, predizione: PredizioneSimulatore) -> Path:
    cartella.mkdir(parents=True, exist_ok=True)
    destinazione = cartella / NOME_PREDIZIONE
    destinazione.write_text(predizione.model_dump_json(indent=2) + "\n")
    return destinazione


def leggi_predizione(file: Path) -> PredizioneSimulatore:
    return PredizioneSimulatore.model_validate_json(file.read_text())
