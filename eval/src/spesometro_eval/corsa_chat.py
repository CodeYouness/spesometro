"""Corsa della chat sul golden set (ticket 08): un database usa e getta con la demo seminata.

Sul server Postgres locale (`EVAL_DATABASE_URL`, come il rigioco del matching) si crea un
database nuovo, lo si migra, ci si semina lo scenario demo del giorno con un utente nuovo, si
aggiungono le offerte sintetiche del golden set, si incorporano le offerte e si fa ogni domanda
con `rispondi` (lo stesso ciclo della pagina `/chat`), in una conversazione nuova per domanda.
Alla fine il database si elimina, anche se la corsa si interrompe.

Usa la rete (modello e embedding): mai in CI (SPEC §4.2).
"""

import asyncio
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel
from spesometro_core import Fonte, StatoProvenienza
from spesometro_core.chat import VERSIONE_PROMPT_CHAT
from spesometro_core.provider.chat import Incorporatore, ProviderChat
from spesometro_db import create_engine, create_session_factory
from spesometro_db.chat import archivia_conversazione
from spesometro_db.chat_risposta import Rifiutata, rispondi
from spesometro_db.chat_strumenti import EsitoTool, StrumentiChat
from spesometro_db.demo.scenario import Scenario, scenario
from spesometro_db.demo.seed import ripristina_demo
from spesometro_db.embedding import incorpora_offerte
from spesometro_db.models import Offer
from sqlalchemy import insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_eval.golden_chat import GoldenChat, OffertaAggiuntiva
from spesometro_eval.rigioco_matching import migra, sul_server

CARTELLA_PREDIZIONE = "chat"
NOME_PREDIZIONE = "risposte.json"

type Fabbrica = async_sessionmaker[AsyncSession]


class RispostaRegistrata(BaseModel):
    id: str
    domanda: str
    testo: str
    errore: bool
    tool_chiamati: list[str]
    ricerche: list[list[str]]
    """I testi delle offerte di ogni `cerca_nei_volantini`, nell'ordine restituito."""
    costo_usd: Decimal
    tempo_s: float


class PredizioneChat(BaseModel):
    modello: str
    versione_prompt: str
    oggi: date
    versione_golden: str
    costo_embedding_usd: Decimal
    risposte: list[RispostaRegistrata]


class StrumentiRegistrati(StrumentiChat):
    """`StrumentiChat` che si ricorda i risultati delle ricerche nei volantini."""

    def __init__(
        self,
        session_factory: Fabbrica,
        *,
        user_id: uuid.UUID,
        oggi: date,
        incorporatore: Incorporatore | None,
    ) -> None:
        super().__init__(session_factory, user_id=user_id, oggi=oggi, incorporatore=incorporatore)
        self.ricerche: list[list[str]] = []

    async def esegui(self, nome: str, argomenti: str) -> EsitoTool:
        esito = await super().esegui(nome, argomenti)
        if nome == "cerca_nei_volantini":
            offerte = json.loads(esito.testo).get("offerte", [])
            self.ricerche.append([o["testo"] for o in offerte])
        return esito


async def aggiungi_offerte(
    session_factory: Fabbrica,
    *,
    user_id: uuid.UUID,
    s: Scenario,
    offerte: list[OffertaAggiuntiva],
) -> None:
    """Le offerte sintetiche del golden set nel volantino della loro catena, senza gruppo."""
    volantini = {v.catena: v for v in s.volantini}
    righe = [
        {
            "id": uuid.uuid4(),
            "user_id": user_id,
            "flyer_id": volantini[o.catena].id,
            "pagina": 1,
            "testo_grezzo": o.testo,
            "prezzo_confezione": o.prezzo,
            "validita_da": volantini[o.catena].validita_da,
            "validita_a": volantini[o.catena].validita_a,
            "fonte": Fonte.VOLANTINO.value,
            "fonte_id": volantini[o.catena].id,
            "confidenza": Decimal(1),
            "stato": StatoProvenienza.RIVISTO.value,
        }
        for o in offerte
    ]
    if righe:
        async with session_factory() as session, session.begin():
            await session.execute(insert(Offer), righe)


async def corri(
    session_factory: Fabbrica,
    golden: GoldenChat,
    *,
    oggi: date,
    provider: ProviderChat,
    incorporatore: Incorporatore,
    orologio: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> PredizioneChat:
    """Semina la demo per un utente nuovo e fa le domande del golden set, una conversazione per
    domanda. Gli errori del servizio diventano risposte d'errore (come nella pagina)."""
    user_id = uuid.uuid4()
    await ripristina_demo(session_factory, user_id=user_id, oggi=oggi)
    await aggiungi_offerte(
        session_factory, user_id=user_id, s=scenario(oggi), offerte=golden.offerte_aggiuntive
    )
    embedding = await incorpora_offerte(
        session_factory, incorporatore, user_id=user_id, valide_il=oggi
    )
    risposte = []
    modello = getattr(provider, "modello", "sconosciuto")
    for d in golden.domande:
        async with session_factory() as session, session.begin():
            await archivia_conversazione(session, user_id=user_id, adesso=orologio())
        strumenti = StrumentiRegistrati(
            session_factory, user_id=user_id, oggi=oggi, incorporatore=incorporatore
        )
        esito = await rispondi(
            session_factory,
            user_id=user_id,
            domanda=d.domanda,
            provider=provider,
            strumenti=strumenti,
            orologio=orologio,
            oggi=oggi,
        )
        if isinstance(esito, Rifiutata):
            registrata = RispostaRegistrata(
                id=d.id,
                domanda=d.domanda,
                testo=esito.messaggio,
                errore=True,
                tool_chiamati=[],
                ricerche=[],
                costo_usd=Decimal(0),
                tempo_s=0.0,
            )
        else:
            registrata = RispostaRegistrata(
                id=d.id,
                domanda=d.domanda,
                testo=esito.risposta.testo,
                errore=esito.risposta.errore,
                tool_chiamati=list(esito.tool_chiamati),
                ricerche=strumenti.ricerche,
                costo_usd=esito.costo_usd,
                tempo_s=esito.tempo_s,
            )
        risposte.append(registrata)
    return PredizioneChat(
        modello=modello,
        versione_prompt=VERSIONE_PROMPT_CHAT,
        oggi=oggi,
        versione_golden=golden.versione,
        costo_embedding_usd=embedding.costo_usd,
        risposte=risposte,
    )


@dataclass(frozen=True, slots=True)
class Servizi:
    provider: ProviderChat
    incorporatore: Incorporatore


def corri_su_database_nuovo(
    url_server: str, golden: GoldenChat, *, oggi: date, servizi: Servizi
) -> PredizioneChat:
    """Database `chat_<id>` nuovo sul server di `url_server`, migrato, eliminato alla fine."""
    nome = f"chat_{uuid.uuid4().hex[:12]}"
    url = make_url(url_server).set(database=nome).render_as_string(hide_password=False)
    sul_server(url_server, f'CREATE DATABASE "{nome}"')
    try:
        migra(url)
        return asyncio.run(_corri_su(url, golden, oggi=oggi, servizi=servizi))
    finally:
        sul_server(url_server, f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)')


async def _corri_su(
    url: str, golden: GoldenChat, *, oggi: date, servizi: Servizi
) -> PredizioneChat:
    engine = create_engine(url, pool_size=2)
    try:
        return await corri(
            create_session_factory(engine),
            golden,
            oggi=oggi,
            provider=servizi.provider,
            incorporatore=servizi.incorporatore,
        )
    finally:
        await engine.dispose()


def scrivi_predizione(
    cartella_base: Path, predizione: PredizioneChat, *, giro: int | None = None
) -> Path:
    """`<cartella_base>/<modello>/chat/risposte.json`, o `.../chat/giro-<n>/risposte.json` per
    una corsa ripetuta (sovrascrive la precedente)."""
    cartella = cartella_base / predizione.modello / CARTELLA_PREDIZIONE
    if giro is not None:
        cartella = cartella / f"giro-{giro}"
    destinazione = cartella / NOME_PREDIZIONE
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    destinazione.write_text(predizione.model_dump_json(indent=2) + "\n")
    return destinazione


def leggi_predizioni_chat(cartella_base: Path) -> dict[str, list[PredizioneChat]]:
    """Modello → le sue corse: `<modello>/chat/risposte.json` e `<modello>/chat/giro-*/...`,
    in ordine di nome. Il modello è quello scritto nella predizione."""
    per_modello: dict[str, list[PredizioneChat]] = {}
    if not cartella_base.is_dir():
        return per_modello
    for cartella in sorted(p for p in cartella_base.iterdir() if p.is_dir()):
        chat = cartella / CARTELLA_PREDIZIONE
        file = sorted(chat.glob(NOME_PREDIZIONE)) + sorted(chat.glob(f"giro-*/{NOME_PREDIZIONE}"))
        for f in file:
            predizione = PredizioneChat.model_validate_json(f.read_text())
            per_modello.setdefault(predizione.modello, []).append(predizione)
    return per_modello
