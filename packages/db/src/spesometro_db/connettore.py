"""Client registrati e collegamenti del connettore MCP (ADR 0038).

Un `McpClient` è un assistente che si è registrato da solo; un `McpCollegamento` lega quel client
a un utente dopo il consenso. I token non stanno nel database (`spesometro_core.gettoni`): qui
c'è la generazione corrente, che cresce a ogni rinnovo.
"""

import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, select, update

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.conti import conto_attivo
from spesometro_db.models import McpClient, McpCollegamento

DURATA_ACCESSO = timedelta(hours=1)
DURATA_RINNOVO = timedelta(days=60)
# Dal consenso, comunque lo si usi: poi serve un consenso nuovo, che riparte da zero.
DURATA_COLLEGAMENTO = timedelta(days=180)
# La generazione precedente vale ancora un poco: risposte perse e chiamate già partite.
TOLLERANZA_ROTAZIONE = timedelta(seconds=60)
CLIENT_MAI_USATO = timedelta(days=7)
CLIENT_ABBANDONATO = timedelta(days=90)


@dataclass(frozen=True, slots=True)
class ClientMcp:
    id: str
    nome: str
    redirect_uris: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Collegamento:
    id: uuid.UUID
    user_id: uuid.UUID
    client_id: str
    nome_client: str
    risorsa: str
    sale: str
    generazione: int
    ruotato_il: datetime
    creato_il: datetime
    ultimo_uso_il: datetime | None
    chiamate: int

    @property
    def finisce_il(self) -> datetime:
        return self.creato_il + DURATA_COLLEGAMENTO

    @property
    def accesso_scade_il(self) -> datetime:
        return min(self.ruotato_il + DURATA_ACCESSO, self.finisce_il)

    @property
    def rinnovo_scade_il(self) -> datetime:
        return min(self.ruotato_il + DURATA_RINNOVO, self.finisce_il)

    def accesso_valido(self, generazione: int, adesso: datetime) -> bool:
        if adesso >= self.finisce_il:
            return False
        if generazione == self.generazione:
            return adesso < self.accesso_scade_il
        return self._appena_ruotata(generazione, adesso)

    def _appena_ruotata(self, generazione: int, adesso: datetime) -> bool:
        return (
            generazione == self.generazione - 1 and adesso - self.ruotato_il <= TOLLERANZA_ROTAZIONE
        )


async def registra_client(
    session_factory: FabbricaSessioni, *, client_id: str, nome: str, redirect_uris: Sequence[str]
) -> None:
    async with session_factory() as session, session.begin():
        session.add(McpClient(id=client_id, nome=nome, redirect_uris=list(redirect_uris)))


async def client_mcp(session_factory: FabbricaSessioni, client_id: str) -> ClientMcp | None:
    async with session_factory() as session:
        riga = await session.get(McpClient, client_id)
    return None if riga is None else ClientMcp(riga.id, riga.nome, tuple(riga.redirect_uris))


def _collegamento(riga: McpCollegamento, nome_client: str) -> Collegamento:
    return Collegamento(
        id=riga.id,
        user_id=riga.user_id,
        client_id=riga.client_id,
        nome_client=nome_client,
        risorsa=riga.risorsa,
        sale=riga.sale,
        generazione=riga.generazione,
        ruotato_il=riga.ruotato_il,
        creato_il=riga.creato_il,
        ultimo_uso_il=riga.ultimo_uso_il,
        chiamate=riga.chiamate,
    )


async def crea_collegamento(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    client_id: str,
    risorsa: str,
    adesso: datetime,
) -> Collegamento | None:
    """Il collegamento nuovo dopo il consenso; quello vecchio dello stesso client si sostituisce.
    `None` se il client nel frattempo è stato eliminato o il conto bloccato."""
    async with session_factory() as session, session.begin():
        nome = await session.scalar(
            update(McpClient)
            .where(McpClient.id == client_id, conto_attivo(user_id))
            .values(usato_il=adesso)
            .returning(McpClient.nome)
        )
        if nome is None:
            return None
        await session.execute(
            delete(McpCollegamento).where(
                McpCollegamento.user_id == user_id, McpCollegamento.client_id == client_id
            )
        )
        riga = McpCollegamento(
            id=uuid.uuid4(),
            user_id=user_id,
            client_id=client_id,
            risorsa=risorsa,
            sale=secrets.token_hex(32),
            generazione=1,
            ruotato_il=adesso,
            creato_il=adesso,
            chiamate=0,
        )
        session.add(riga)
        await session.flush()
        return _collegamento(riga, nome)


async def leggi_collegamento(
    session_factory: FabbricaSessioni, collegamento_id: uuid.UUID
) -> Collegamento | None:
    """Per identificativo, senza utente: lo usa solo la verifica dei token, che dal collegamento
    ricava di chi è la chiamata. Nessuno se il conto è bloccato."""
    async with session_factory() as session:
        riga = (
            await session.execute(
                select(McpCollegamento, McpClient.nome)
                .join(McpClient, McpClient.id == McpCollegamento.client_id)
                .where(McpCollegamento.id == collegamento_id, conto_attivo(McpCollegamento.user_id))
            )
        ).one_or_none()
        return None if riga is None else _collegamento(riga[0], riga[1])


async def ruota(
    session_factory: FabbricaSessioni,
    *,
    collegamento_id: uuid.UUID,
    generazione: int,
    adesso: datetime,
) -> Collegamento | None:
    """Il rinnovo con un token autentico della `generazione`: la generazione corrente avanza, la
    precedente entro `TOLLERANZA_ROTAZIONE` ridà quella corrente (risposta persa). Una più
    vecchia, o un rinnovo scaduto, elimina il collegamento: il token è rubato o perso. Di un
    conto bloccato non si rinnova nulla."""
    async with session_factory() as session, session.begin():
        # Il client in uso non è abbandonato. Prima del blocco sul collegamento, nello stesso
        # ordine di `crea_collegamento`: due transazioni insieme non si aspettano a vicenda.
        suo_client = select(McpCollegamento.client_id).where(McpCollegamento.id == collegamento_id)
        await session.execute(
            update(McpClient)
            .where(McpClient.id == suo_client.scalar_subquery())
            .values(usato_il=adesso)
        )
        riga = await session.scalar(
            select(McpCollegamento)
            .where(McpCollegamento.id == collegamento_id, conto_attivo(McpCollegamento.user_id))
            .with_for_update()
        )
        if riga is None:
            return None
        letto = _collegamento(riga, "")
        scaduto = adesso >= letto.rinnovo_scade_il
        if not scaduto and generazione == riga.generazione:
            riga.generazione += 1
            riga.ruotato_il = adesso
            await session.flush()
        elif scaduto or not letto._appena_ruotata(generazione, adesso):
            await session.delete(riga)
            return None
        return _collegamento(riga, "")


async def segna_uso(
    session_factory: FabbricaSessioni, collegamento_id: uuid.UUID, *, adesso: datetime
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            update(McpCollegamento)
            .where(McpCollegamento.id == collegamento_id)
            .values(ultimo_uso_il=adesso, chiamate=McpCollegamento.chiamate + 1)
        )


async def collegamenti_dell_utente(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID
) -> list[Collegamento]:
    async with session_factory() as session:
        righe = await session.execute(
            select(McpCollegamento, McpClient.nome)
            .join(McpClient, McpClient.id == McpCollegamento.client_id)
            .where(McpCollegamento.user_id == user_id)
            .order_by(McpCollegamento.creato_il.desc(), McpCollegamento.id)
        )
        return [_collegamento(riga, nome) for riga, nome in righe]


async def scollega(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, collegamento_id: uuid.UUID
) -> bool:
    """Elimina il collegamento dell'utente: i suoi token smettono subito di valere."""
    async with session_factory() as session, session.begin():
        tolto = await session.scalar(
            delete(McpCollegamento)
            .where(McpCollegamento.id == collegamento_id, McpCollegamento.user_id == user_id)
            .returning(McpCollegamento.id)
        )
    return tolto is not None


async def pulisci_connettore(session_factory: FabbricaSessioni, *, adesso: datetime) -> None:
    """Via i collegamenti scaduti, i client mai usati e quelli senza più
    collegamenti da tempo."""
    con_collegamento = exists().where(McpCollegamento.client_id == McpClient.id)
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(McpCollegamento).where(
                (McpCollegamento.ruotato_il <= adesso - DURATA_RINNOVO)
                | (McpCollegamento.creato_il <= adesso - DURATA_COLLEGAMENTO)
            )
        )
        await session.execute(
            delete(McpClient).where(
                ~con_collegamento,
                (McpClient.usato_il.is_(None) & (McpClient.creato_il < adesso - CLIENT_MAI_USATO))
                | (McpClient.usato_il < adesso - CLIENT_ABBANDONATO),
            )
        )
