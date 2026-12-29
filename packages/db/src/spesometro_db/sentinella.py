"""La sentinella (ADR 0040): cerca i guasti di produzione che nessuno vede e avvia Claude.

La lancia `.github/workflows/sentinella.yml` ogni mezz'ora, fuori dal processo dell'app: se l'app
è ferma, la sentinella gira lo stesso. Legge soltanto: nessuna scrittura nel database, nessun
modello chiamato, nessun `Job` rimesso in coda.

    python -m spesometro_db.sentinella --stato stato.json

Gli eventi immediati (CI, Backup o deploy falliti) li avvisa il workflow da solo, con `curl`.

Il log è pubblico (repo pubblico) e l'avviso esce verso Claude: solo tipi di lavoro, tipi di
errore, conteggi, la spesa e i MB del database. Mai id, messaggi d'errore, righe di scontrini, URL del database.

Un guasto ha una chiave. Lo stato, tra un giro e l'altro, è l'insieme delle chiavi attive: si
avvisa solo per quelle nuove, e una chiave che sparisce (guasto rientrato) può avvisare di nuovo.
Se l'avviso non parte, lo stato non si salva e il comando esce con 1: riprova il giro dopo e
GitHub manda l'email del run fallito.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from spesometro_core.chat import MESSAGGIO_TRONCATA
from spesometro_core.enumerazioni import StatoJob
from spesometro_core.guardrail import (
    FUSO_DEI_LIMITI,
    TIPI_JOB_LLM,
    allarme_da_ambiente,
    giorno_italiano,
)
from sqlalchemy import and_, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from spesometro_db.conti import conto_attivo
from spesometro_db.eliminazione import ERRORE_CONTO_BLOCCATO
from spesometro_db.engine import create_engine, create_session_factory
from spesometro_db.guardrail import TIPO_MATCHING_SCONTRINO, pagato_tra, spesa_pagata
from spesometro_db.magazzino import CHIAVE_GIORNO, TIPO_RICALCOLO_MAGAZZINO
from spesometro_db.models import ChatMessage, Job, User

FINESTRA_FALLITI = timedelta(days=7)
# Un volantino lungo tiene in coda le sue pagine per decine di minuti: sotto le 2 ore è normale.
ATTESA_MASSIMA = timedelta(hours=2)
# Il worker libera i lease scaduti a ogni giro: uno scaduto da mezz'ora dice che è fermo.
LEASE_SCADUTO_DA = timedelta(minutes=30)
ORA_CONTROLLO_NOTTURNO = 5  # il ricalcolo si accoda alle 3 in Italia
ERRORI_CHAT = 2
SOGLIA_SPESA = Decimal("0.8")  # dell'allarme globale
ETA_MASSIMA_BACKUP = timedelta(days=8)
# Il piano gratuito di Supabase dà 500 MB all'organizzazione, tutti i progetti insieme (pagina
# «Database size» letta il 30/12): qui si vede solo il nostro. Più gradini e non uno: dopo una
# pulizia lo spazio torna riusabile ma la dimensione non scende, e un guasto attivo avvisa una
# volta sola.
LIMITE_SPAZIO_MB = 500
GRADINI_SPAZIO_MB = (350, 425, 475)
# Errori del file caricato, non dell'app: chi l'ha caricato vede già il messaggio.
ERRORI_DEL_FILE = frozenset({"ErrorePdf", "ErroreImmagine", "ErroreScontrinoTroppoLungo"})

TENTATIVI_SITO = 4
PAUSA_SITO_S = 45.0  # quattro prove in poco più di due minuti: un deploy non è un guasto
TIMEOUT_HTTP_S = 15.0

CHIAVE_SPESA = "spesa"  # oltre l'80% dell'allarme globale
CHIAVE_ALLARME = "allarme"  # allarme globale raggiunto
CHIAVE_SITO = "sito"
CHIAVE_SPAZIO = "spazio"
CHIAVE_DATABASE = "database"
CHIAVE_BACKUP = "backup"
_CHIAVI_FUORI_DAL_DATABASE = frozenset({CHIAVE_SITO, CHIAVE_DATABASE, CHIAVE_BACKUP})


class SegretiMancanti(Exception):
    """`CLAUDE_FIRE_URL` o `CLAUDE_FIRE_TOKEN` non impostati."""


@dataclass(frozen=True, slots=True)
class Guasto:
    chiave: str
    testo: str


def tipo_errore(errore: str | None) -> str:
    """Il solo tipo dell'errore di un `Job`: il messaggio dopo i due punti non esce mai, e un
    testo che non è un nome di classe («lease scaduto: …») diventa un'etichetta fissa."""
    testa = (errore or "").split(":", 1)[0].strip()
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,59}", testa):
        return testa
    if testa in {"lease scaduto", "interrotto da un riavvio"}:
        return testa
    return "altro errore"


async def guasti_del_database(
    session: AsyncSession, *, adesso: datetime, allarme: Decimal
) -> list[Guasto]:
    """`Job` falliti e fermi, ricalcolo notturno mancante, chat in errore, spesa vicina
    all'`allarme` globale. Sopra l'allarme il worker lascia in coda i lavori a pagamento: è
    l'attesa voluta, un guasto solo al giorno (`allarme:`) e non lavori fermi. Il giorno dopo la
    coda può metterci ore a smaltirsi: finché avanza, non è ferma."""
    inizio, fine = giorno_italiano(adesso)
    spesa = await spesa_pagata(session, adesso=adesso)
    attesa_normale = spesa >= allarme or await _coda_a_pagamento_avanza(session, adesso)
    guasti = [
        *await _falliti(session, adesso),
        *await _fermi(
            session, adesso, in_attesa_normale=TIPI_JOB_LLM if attesa_normale else frozenset()
        ),
    ]
    oggi = adesso.astimezone(FUSO_DEI_LIMITI)
    giorno = oggi.date().isoformat()
    if oggi.hour >= ORA_CONTROLLO_NOTTURNO and await _manca_il_notturno(session, giorno):
        guasti.append(
            Guasto(
                f"notturno:{giorno}",
                f"Il ricalcolo notturno del {giorno} non è partito: il worker potrebbe essere "
                "fermo anche se /health risponde.",
            )
        )
    # Una risposta troncata è salvata come errore, ma col suo testo: il servizio ha risposto e
    # l'utente la vede già spiegata.
    errori_chat = await session.scalar(
        select(func.count()).where(
            ChatMessage.errore.is_(True),
            ChatMessage.testo != MESSAGGIO_TRONCATA,
            ChatMessage.creato_il >= inizio,
            ChatMessage.creato_il < fine,
        )
    )
    if errori_chat >= ERRORI_CHAT:
        guasti.append(Guasto(f"chat:{giorno}", f"Chat: {errori_chat} risposte in errore oggi."))
    if spesa >= allarme:
        guasti.append(
            Guasto(
                f"{CHIAVE_ALLARME}:{giorno}",
                f"Spesa dei modelli di oggi: {spesa:.2f} $, raggiunto l'allarme di {allarme} $. "
                "I lavori a pagamento aspettano domani.",
            )
        )
    elif spesa >= allarme * SOGLIA_SPESA:
        guasti.append(
            Guasto(
                f"{CHIAVE_SPESA}:{giorno}",
                f"Spesa dei modelli di oggi: {spesa:.2f} $ su un allarme di "
                f"{allarme} $ (oltre l'80%). All'allarme i lavori a pagamento aspettano domani.",
            )
        )
    return guasti


async def _falliti(session: AsyncSession, adesso: datetime) -> list[Guasto]:
    """I `Job` `failed` degli ultimi 7 giorni, raggruppati per tipo, errore e giorno. Fuori
    quelli che una riprova (un `Job` successivo uguale) ha già portato a termine e quelli chiusi
    apposta dal blocco di un conto."""
    riprova = aliased(Job)
    # Lo stesso scontrino con meno righe da abbinare è lo stesso lavoro: `righe` nel payload
    # serve solo alla stima del costo.
    stesso_scontrino = and_(
        Job.tipo == TIPO_MATCHING_SCONTRINO,
        riprova.payload["receipt_id"].astext == Job.payload["receipt_id"].astext,
    )
    recuperato = exists().where(
        riprova.user_id == Job.user_id,
        riprova.tipo == Job.tipo,
        or_(riprova.payload == Job.payload, stesso_scontrino),
        riprova.creato_il > Job.creato_il,
        riprova.stato == StatoJob.DONE.value,
    )
    righe = await session.execute(
        select(Job.tipo, Job.errore, Job.creato_il).where(
            Job.stato == StatoJob.FAILED.value,
            Job.creato_il > adesso - FINESTRA_FALLITI,
            ~recuperato,
            Job.errore.is_distinct_from(ERRORE_CONTO_BLOCCATO),
        )
    )
    conti: dict[tuple[str, str, str], int] = {}
    for tipo, errore, creato_il in righe:
        nome = tipo_errore(errore)
        if nome in ERRORI_DEL_FILE:
            continue
        chiave = (tipo, nome, creato_il.astimezone(FUSO_DEI_LIMITI).date().isoformat())
        conti[chiave] = conti.get(chiave, 0) + 1
    return [
        Guasto(
            f"fallito:{tipo}:{nome}:{giorno}",
            f"Lavori falliti: {quanti} di tipo {tipo}, creati il {giorno}, errore {nome}.",
        )
        for (tipo, nome, giorno), quanti in sorted(conti.items())
    ]


async def _coda_a_pagamento_avanza(session: AsyncSession, adesso: datetime) -> bool:
    """Un `Job` a pagamento è in esecuzione col lease valido, o si è chiuso nelle ultime 2 ore
    (`pagato_il`, o `creato_il` per quelli che non hanno speso)."""
    return bool(
        await session.scalar(
            select(
                exists().where(
                    Job.tipo.in_(TIPI_JOB_LLM),
                    or_(
                        and_(Job.stato == StatoJob.RUNNING.value, Job.lease_scade_il > adesso),
                        and_(
                            Job.stato.in_([StatoJob.DONE.value, StatoJob.FAILED.value]),
                            pagato_tra(adesso - ATTESA_MASSIMA, adesso),
                        ),
                    ),
                )
            )
        )
    )


async def _fermi(
    session: AsyncSession, adesso: datetime, *, in_attesa_normale: Collection[str]
) -> list[Guasto]:
    """`Job` in attesa da più di 2 ore, salvo i tipi `in_attesa_normale` e quelli dei conti
    bloccati, che la coda salta apposta, o `running` col lease
    scaduto da più di 30 minuti: questi sempre, nessuna attesa li spiega."""
    righe = await session.execute(
        select(Job.tipo, func.count())
        .where(
            or_(
                and_(
                    Job.stato == StatoJob.PENDING.value,
                    Job.tipo.not_in(in_attesa_normale),
                    func.coalesce(Job.lease_scade_il, Job.creato_il) < adesso - ATTESA_MASSIMA,
                    conto_attivo(Job.user_id),
                ),
                and_(
                    Job.stato == StatoJob.RUNNING.value,
                    Job.lease_scade_il < adesso - LEASE_SCADUTO_DA,
                ),
            ),
        )
        .group_by(Job.tipo)
        .order_by(Job.tipo)
    )
    return [
        Guasto(f"fermo:{tipo}", f"Lavori fermi in coda: {quanti} di tipo {tipo}.")
        for tipo, quanti in righe
    ]


async def _manca_il_notturno(session: AsyncSession, giorno: str) -> bool:
    if not await session.scalar(select(exists().where(User.bloccato_il.is_(None)))):
        return False
    return not await session.scalar(
        select(
            exists().where(
                Job.tipo == TIPO_RICALCOLO_MAGAZZINO,
                Job.payload[CHIAVE_GIORNO].astext == giorno,
            )
        )
    )


def guasto_del_sito(
    url: str, *, leggi: Callable[[str], int], dormi: Callable[[float], None] = time.sleep
) -> Guasto | None:
    """`/health` provato quattro volte in due minuti; `leggi` restituisce lo status HTTP."""
    esito = ""
    for tentativo in range(TENTATIVI_SITO):
        if tentativo:
            dormi(PAUSA_SITO_S)
        try:
            status = leggi(url)
        except OSError as errore:  # `URLError` e i timeout sono `OSError`
            esito = type(errore).__name__
            continue
        if status == 200:
            return None
        esito = f"HTTP {status}"
    return Guasto(CHIAVE_SITO, f"L'app non risponde: {TENTATIVI_SITO} prove su /health, {esito}.")


def guasto_del_backup(ultimo_riuscito: datetime | None, *, adesso: datetime) -> Guasto | None:
    if ultimo_riuscito is not None and adesso - ultimo_riuscito <= ETA_MASSIMA_BACKUP:
        return None
    quando = "mai" if ultimo_riuscito is None else f"{ultimo_riuscito:%d/%m/%Y}"
    return Guasto(
        CHIAVE_BACKUP, f"Nessun backup riuscito da oltre 8 giorni (ultimo riuscito: {quando})."
    )


def _fatto(chiave: str) -> str:
    """Spesa vicina all'allarme e allarme raggiunto nello stesso giorno sono un fatto solo."""
    tipo, _, giorno = chiave.partition(":")
    return f"{CHIAVE_SPESA}:{giorno}" if tipo == CHIAVE_ALLARME else chiave


def da_avvisare(
    attivi: Iterable[Guasto],
    prima: set[str],
    *,
    database_letto: bool = True,
    backup_letto: bool = True,
) -> tuple[list[Guasto], set[str]]:
    """I guasti nuovi e lo stato da salvare. Una fonte illeggibile lascia le sue chiavi com'erano:
    al ritorno non si avvisa due volte dello stesso guasto. Così anche la spesa del giorno che passa
    dall'80% all'allarme: il secondo si legge nel log."""
    attivi = list(attivi)
    dopo = {g.chiave for g in attivi}
    if not database_letto:
        dopo |= prima - _CHIAVI_FUORI_DAL_DATABASE
    if not backup_letto:
        dopo |= prima & {CHIAVE_BACKUP}
    gia_avvisati = {_fatto(chiave) for chiave in prima}
    return [g for g in attivi if _fatto(g.chiave) not in gia_avvisati], dopo


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_HTTP_S) as risposta:
            return risposta.status
    except urllib.error.HTTPError as errore:
        return errore.code


async def spazio_mb(session: AsyncSession) -> int:
    """I MB che Supabase conta: la somma di tutti i database del progetto, non solo il nostro.
    Un database senza permesso di accesso si salta: la misura non deve far fallire il giro."""
    byte = await session.scalar(
        text(
            "SELECT sum(pg_database_size(oid)) FROM pg_database"
            " WHERE has_database_privilege(oid, 'CONNECT')"
        )
    )
    return int(byte or 0) // (1024 * 1024)


def guasti_dello_spazio(mb: int) -> list[Guasto]:
    """Un guasto per ogni gradino superato, così ognuno avvisa la sua volta."""
    return [
        Guasto(
            f"{CHIAVE_SPAZIO}:{gradino}",
            f"Spazio del database: {mb} MB, sopra i {gradino} (il piano ne dà {LIMITE_SPAZIO_MB}).",
        )
        for gradino in GRADINI_SPAZIO_MB
        if mb >= gradino
    ]


def _ultimo_backup(repo: str, token: str) -> datetime | None:
    richiesta = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/backup.yml/runs"
        "?status=success&branch=main&per_page=1",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(richiesta, timeout=TIMEOUT_HTTP_S) as risposta:
        run = json.load(risposta)["workflow_runs"]
    return datetime.fromisoformat(run[0]["created_at"]) if run else None


def avvia_claude(testo: str) -> None:
    """POST all'attività «Allarme di Spesometro». Un secret mancante è un errore, non un silenzio:
    il run fallisce e GitHub manda l'email."""
    url, token = os.environ.get("CLAUDE_FIRE_URL"), os.environ.get("CLAUDE_FIRE_TOKEN")
    if not url or not token:
        raise SegretiMancanti
    richiesta = urllib.request.Request(
        url,
        data=json.dumps({"text": testo}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    # Nessun nuovo tentativo: ogni richiesta riuscita apre un thread, un doppione ne aprirebbe due.
    with urllib.request.urlopen(richiesta, timeout=60):
        pass


async def _leggi_database(adesso: datetime, allarme: Decimal) -> tuple[list[Guasto], Decimal, int]:
    engine = create_engine(pool_size=1)
    try:
        async with asyncio.timeout(60), create_session_factory(engine)() as session:
            guasti = await guasti_del_database(session, adesso=adesso, allarme=allarme)
            spesa = Decimal(0)
            for giorni in range(7):
                spesa += await spesa_pagata(session, adesso=adesso - timedelta(days=giorni))
            spazio = await spazio_mb(session)
            return guasti + guasti_dello_spazio(spazio), spesa, spazio
    finally:
        await engine.dispose()


def _controlla(percorso_stato: Path, adesso: datetime) -> int:
    # Un valore non valido ferma il comando prima di tutto: il run fallisce e GitHub lo scrive.
    allarme = allarme_da_ambiente(os.environ)
    prima = set(json.loads(percorso_stato.read_text())) if percorso_stato.exists() else set()
    attivi: list[Guasto] = []
    sito = guasto_del_sito(os.environ["HEALTH_URL"], leggi=_status)
    if sito:
        attivi.append(sito)
    try:
        del_database, spesa, spazio = asyncio.run(_leggi_database(adesso, allarme))
    except Exception as errore:
        # Solo il tipo: il messaggio potrebbe portare host e utente del database.
        database_letto = False
        attivi.append(Guasto(CHIAVE_DATABASE, f"Database non leggibile ({type(errore).__name__})."))
    else:
        database_letto = True
        attivi += del_database
        print(f"Spesa dei modelli negli ultimi 7 giorni: {spesa:.2f} $")
        print(f"Spazio del database: {spazio} MB su {LIMITE_SPAZIO_MB}")
    try:
        ultimo = _ultimo_backup(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    except Exception as errore:
        # GitHub che non risponde non deve fermare l'avviso degli altri guasti.
        backup_letto = False
        print(f"::warning::Età del backup non letta ({type(errore).__name__}).")
    else:
        backup_letto = True
        backup = guasto_del_backup(ultimo, adesso=adesso)
        if backup:
            attivi.append(backup)

    nuovi, dopo = da_avvisare(
        attivi, prima, database_letto=database_letto, backup_letto=backup_letto
    )
    chiavi_nuove = {g.chiave for g in nuovi}
    for guasto in attivi:
        print(f"- {guasto.testo}{' (nuovo)' if guasto.chiave in chiavi_nuove else ''}")
    if not attivi:
        print("Nessun guasto attivo.")
    if nuovi:
        avvia_claude("Guasti nuovi:\n" + "\n".join(f"- {g.testo}" for g in nuovi))
    percorso_stato.write_text(json.dumps(sorted(dopo)))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spesometro_db.sentinella")
    parser.add_argument(
        "--stato", type=Path, required=True, help="file JSON con i guasti già avvisati"
    )
    args = parser.parse_args(argv)
    try:
        return _controlla(args.stato, datetime.now(UTC))
    except (OSError, SegretiMancanti, ValueError) as errore:  # `HTTPError` di Claude compreso
        codice = getattr(errore, "code", "")
        print(f"::error::Sentinella: {type(errore).__name__} {codice}".rstrip(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
