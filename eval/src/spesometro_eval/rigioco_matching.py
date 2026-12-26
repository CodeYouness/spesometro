"""Rigioco del matching sul golden set (ticket 20, ADR 0021).

Gli scontrini annotati del golden set (le righe annotate, non un'estrazione) si caricano in
ordine di data in un database nuovo, quindi a catalogo vuoto, e passano per la stessa
orchestrazione del `Job` di matching (`spesometro_db.matching.abbina_scontrino`). L'esito riga
per riga diventa una `PredizioneMatching` (ticket 19).
"""

import asyncio
import json
import os
import time as orologio
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import spesometro_db
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from spesometro_core import Fonte, Scontrino, StatoProvenienza
from spesometro_core.decisione_matching import SOGLIA_ALTA, SOGLIA_BASSA
from spesometro_core.matching_modello import RIGHE_PER_BLOCCO, VERSIONE_PROMPT_MATCHING
from spesometro_core.provider.base import Provider, RispostaProvider, Turno
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, abbina_scontrino
from spesometro_db.models import Receipt, ReceiptLine
from sqlalchemy import insert, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from spesometro_eval.caricamento import CARTELLA_MATCHING, ErroreGolden
from spesometro_eval.modelli import (
    AnnotazioneScontrino,
    CandidatoRigioco,
    PredizioneMatching,
    RigaRigioco,
    SoglieRigioco,
)

OPZIONE_DATABASE = "--database-url"
VARIABILE_DATABASE = "EVAL_DATABASE_URL"
"""Mai `DATABASE_URL`: è quella dell'app, che punta a Supabase."""
HOST_LOCALI = frozenset({"127.0.0.1", "localhost", "::1"})
"""La protezione dal database vero: il rigioco gira solo su un Postgres in locale."""
NOME_CHIAMATE = "chiamate.json"
"""Le misure delle chiamate al modello, accanto alla predizione."""
NOME_PREDIZIONE = "rigioco.json"
"""Il file della predizione dentro `<predizioni>/<modello>/matching/`."""
ALEMBIC_INI = Path(spesometro_db.__file__).resolve().parents[2] / "alembic.ini"
"""`packages/db/alembic.ini`: l'eval gira solo nel workspace, dove `spesometro-db` è editable."""


class ErroreRigioco(Exception):
    """Il rigioco non parte (URL del database, provider, server spento) o si è interrotto.
    Mai password nel messaggio."""


type Posizione = tuple[str, int]
"""(scontrino del golden set, posizione della riga contando da 1)."""


@dataclass(frozen=True, slots=True)
class ScontrinoDaRigiocare:
    nome: str
    """Nome del file del golden set, senza `.json`."""
    data_ora: datetime
    contenuto: Scontrino
    posizioni: tuple[Posizione, ...] | None = None
    """Per uno scontrino unito: da dove viene ogni riga. `None`: le righe sono le sue."""


def unisci_scontrini(
    scontrini: Sequence[ScontrinoDaRigiocare], righe_minime: int
) -> list[ScontrinoDaRigiocare]:
    """Scontrini lunghi da quelli del golden set, già in ordine: si uniscono i consecutivi della
    stessa catena finché non arrivano a `righe_minime`. Ogni riga tiene la posizione d'origine,
    così le etichette e le metriche restano quelle del golden set."""
    uniti: list[ScontrinoDaRigiocare] = []
    for s in scontrini:
        sue = tuple((s.nome, n) for n in range(1, len(s.contenuto.righe) + 1))
        ultimo = uniti[-1] if uniti else None
        if (
            ultimo is not None
            and ultimo.posizioni is not None
            and ultimo.contenuto.catena == s.contenuto.catena
            and len(ultimo.posizioni) < righe_minime
        ):
            righe = [*ultimo.contenuto.righe, *s.contenuto.righe]
            uniti[-1] = replace(
                ultimo,
                contenuto=ultimo.contenuto.model_copy(update={"righe": righe}),
                posizioni=ultimo.posizioni + sue,
            )
        else:
            uniti.append(replace(s, posizioni=sue))
    return uniti


class ProviderMisurato:
    """Passa ogni chiamata al provider vero e ne tiene le misure (mai i testi): righe chieste,
    token, durata, motivo di arresto o tipo dell'errore."""

    def __init__(self, provider: Provider) -> None:
        self._provider = provider
        self.modello = provider.modello
        self.chiamate: list[dict[str, Any]] = []

    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        misura: dict[str, Any] = {"righe": prompt.count('"testo_grezzo":')}
        self.chiamate.append(misura)
        inizio = orologio.perf_counter()
        try:
            risposta = await self._provider.genera(immagini, prompt, schema, turni_precedenti)
        except BaseException as errore:
            misura["errore"] = type(errore).__name__
            raise
        finally:
            misura["tempo_s"] = round(orologio.perf_counter() - inizio, 1)
        misura |= {
            "token_ingresso": risposta.token_ingresso,
            "token_uscita": risposta.token_uscita,
            "motivo_arresto": risposta.motivo_arresto.value,
        }
        return risposta


def scontrini_in_ordine(
    scontrini: Sequence[tuple[Path, AnnotazioneScontrino]],
) -> list[ScontrinoDaRigiocare]:
    """Gli scontrini del golden set in ordine di data e ora (a parità, di nome).

    Senza ora, lo scontrino va a mezzanotte del suo giorno; senza data non ha posto nell'ordine:
    errore che nomina il file.
    """
    da_rigiocare = []
    for file, a in scontrini:
        if a.contenuto.data is None:
            raise ErroreGolden(
                f"{file}: campo 'contenuto.data' mancante: il rigioco ordina per data"
            )
        da_rigiocare.append(
            ScontrinoDaRigiocare(
                nome=file.stem,
                data_ora=datetime.combine(a.contenuto.data, a.contenuto.ora or time()),
                contenuto=a.contenuto,
            )
        )
    return sorted(da_rigiocare, key=lambda s: (s.data_ora, s.nome))


class _IdStabili:
    """Id del rigioco (`p1`, `g1`…) in ordine di comparsa, al posto degli UUID del database:
    due rigiochi che decidono allo stesso modo scrivono le stesse righe."""

    def __init__(self, prefisso: str) -> None:
        self._prefisso = prefisso
        self._ids: dict[uuid.UUID, str] = {}

    def __call__(self, valore: uuid.UUID | None) -> str | None:
        if valore is None:
            return None
        return self._ids.setdefault(valore, f"{self._prefisso}{len(self._ids) + 1}")


def predizione_matching(
    posizioni: Mapping[uuid.UUID, Posizione],
    esiti: Sequence[EsitoMatching],
    *,
    modello: str,
) -> PredizioneMatching:
    """Gli esiti di `abbina_scontrino`, nell'ordine del rigioco, → la predizione del ticket 19.

    `posizioni`: da id della `ReceiptLine` a scontrino e riga del golden set. Le righe stanno
    nell'ordine degli esiti e, dentro uno scontrino, della posizione. Modello e versione del
    prompt sono quelli degli esiti (`modello` se non ce ne sono); costo e tempo (del modello)
    sono la somma su tutto il rigioco. Soglie: quelle del dominio con cui si è rigiocato.
    """
    prodotto, gruppo = _IdStabili("p"), _IdStabili("g")
    righe = []
    for esito in esiti:
        for riga in sorted(esito.righe, key=lambda r: posizioni[r.receipt_line_id]):
            scontrino, posizione = posizioni[riga.receipt_line_id]
            righe.append(
                RigaRigioco(
                    scontrino=scontrino,
                    riga=posizione,
                    passo=riga.passo,
                    motivo=riga.motivo if riga.passo is None else None,
                    prodotto=prodotto(riga.product_id),
                    gruppo=gruppo(riga.group_id),
                    candidati=[
                        CandidatoRigioco(prodotto=prodotto(c.product_id), somiglianza=c.somiglianza)
                        for c in riga.candidati
                    ],
                )
            )
    return PredizioneMatching(
        modello=esiti[0].modello if esiti else modello,
        versione_prompt=esiti[0].versione_prompt if esiti else VERSIONE_PROMPT_MATCHING,
        costo_usd=sum((e.costo_usd for e in esiti), Decimal(0)),
        tempo_s=sum(e.tempo_s for e in esiti),
        soglie=SoglieRigioco(alta=SOGLIA_ALTA, bassa=SOGLIA_BASSA),
        righe=righe,
    )


@dataclass(frozen=True, slots=True)
class ValoriScontrino:
    """Valori pronti per l'inserimento: il `Receipt`, le sue righe e la loro posizione."""

    receipt: dict[str, Any]
    righe: list[dict[str, Any]]
    posizioni: dict[uuid.UUID, Posizione]


def valori_da_caricare(
    scontrino: ScontrinoDaRigiocare, *, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> ValoriScontrino:
    """Le righe annotate dello scontrino come le salverebbe la conferma della bozza: `auto`,
    fonte lo scontrino, senza prodotto (quindi da abbinare)."""
    righe = [
        {
            "id": uuid.uuid4(),
            "user_id": user_id,
            "receipt_id": receipt_id,
            "testo_grezzo": riga.testo_grezzo,
            "quantita": riga.quantita,
            "prezzo": riga.prezzo,
            "sconto": riga.sconto,
            "fonte": Fonte.SCONTRINO.value,
            "fonte_id": receipt_id,
            "stato": StatoProvenienza.AUTO.value,
            "product_id": None,
        }
        for riga in scontrino.contenuto.righe
    ]
    return ValoriScontrino(
        receipt={
            "id": receipt_id,
            "user_id": user_id,
            "catena": scontrino.contenuto.catena.value,
            "data_ora": scontrino.data_ora,
            "totale": scontrino.contenuto.totale,
        },
        righe=righe,
        posizioni={
            r["id"]: posizione
            for r, posizione in zip(
                righe,
                scontrino.posizioni or [(scontrino.nome, n + 1) for n in range(len(righe))],
                strict=True,
            )
        },
    )


async def rigioca(
    session_factory: async_sessionmaker[AsyncSession],
    provider: Provider,
    scontrini: Sequence[ScontrinoDaRigiocare],
    *,
    righe_per_blocco: int = RIGHE_PER_BLOCCO,
) -> PredizioneMatching:
    """Un utente nuovo (catalogo vuoto); per ogni scontrino, in ordine: lo carica e lo abbina con
    `abbina_scontrino`, la stessa orchestrazione del `Job`. Al modello vanno solo le righe."""
    user_id = uuid.uuid4()
    await crea_profilo(session_factory, user_id)
    posizioni: dict[uuid.UUID, Posizione] = {}
    esiti: list[EsitoMatching] = []
    for scontrino in scontrini:
        receipt_id = uuid.uuid4()
        valori = valori_da_caricare(scontrino, user_id=user_id, receipt_id=receipt_id)
        async with session_factory() as session, session.begin():
            await session.execute(insert(Receipt).values(**valori.receipt))
            if valori.righe:
                await session.execute(insert(ReceiptLine), valori.righe)
        posizioni |= valori.posizioni
        esito = await abbina_scontrino(
            session_factory,
            provider,
            user_id=user_id,
            receipt_id=receipt_id,
            righe_per_blocco=righe_per_blocco,
        )
        assert esito is not None  # il `Receipt` è appena stato creato per questo utente
        esiti.append(esito)
    return predizione_matching(posizioni, esiti, modello=provider.modello)


type Fabbrica = async_sessionmaker[AsyncSession]


def su_database_usa_e_getta[T](
    url_server: str, prefisso: str, corri: Callable[[Fabbrica], Awaitable[T]]
) -> T:
    """Crea `<prefisso>_<id>` sul server di `url_server`, lo porta all'ultima revisione con
    Alembic, ci esegue `corri` e alla fine lo elimina, anche se `corri` fallisce.

    Così ogni corsa parte da un database vuoto e quello di `url_server` non si tocca. Docker non
    si avvia né si cerca: il server deve essere già acceso. Un solo event loop per tutta la
    corsa: i client degli SDK non sopravvivono al loro loop.
    """
    nome = f"{prefisso}_{uuid.uuid4().hex[:12]}"
    url = make_url(url_server).set(database=nome).render_as_string(hide_password=False)
    sul_server(url_server, f'CREATE DATABASE "{nome}"')
    try:
        migra(url)

        async def esegui() -> T:
            engine = create_engine(url, pool_size=2)
            try:
                return await corri(create_session_factory(engine))
            finally:
                await engine.dispose()

        return asyncio.run(esegui())
    finally:
        sul_server(url_server, f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)')


def rigioca_su_database_nuovo(
    url_server: str,
    provider: Provider,
    scontrini: Sequence[ScontrinoDaRigiocare],
    *,
    righe_per_blocco: int = RIGHE_PER_BLOCCO,
) -> PredizioneMatching:
    """Il rigioco su un database `rigioco_<id>` usa e getta: il catalogo parte vuoto."""
    return su_database_usa_e_getta(
        url_server,
        "rigioco",
        lambda fabbrica: rigioca(fabbrica, provider, scontrini, righe_per_blocco=righe_per_blocco),
    )


def sul_server(url_server: str, sql: str) -> None:
    """Un comando fuori transazione (`CREATE`/`DROP DATABASE`) sul server di `url_server`."""

    async def esegui() -> None:
        engine = create_engine(url_server, pool_size=1)
        try:
            async with engine.connect() as connessione:
                autocommit = await connessione.execution_options(isolation_level="AUTOCOMMIT")
                await autocommit.execute(text(sql))
        finally:
            await engine.dispose()

    try:
        asyncio.run(esegui())
    except (OSError, DBAPIError) as e:
        indirizzo = make_url(url_server)
        raise ErroreRigioco(
            f"Postgres usa e getta non raggiungibile su {indirizzo.host}:{indirizzo.port} "
            f"({type(e).__name__}): avvialo con il comando di eval/README.md"
        ) from None


def migra(url: str) -> None:
    """Alembic all'ultima revisione. L'`env.py` delle migrazioni legge `DATABASE_URL`: la si
    imposta solo per la durata della migrazione e poi si rimette com'era."""
    precedente = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        command.upgrade(Config(str(ALEMBIC_INI)), "head")
    finally:
        if precedente is None:
            del os.environ["DATABASE_URL"]
        else:
            os.environ["DATABASE_URL"] = precedente


def scrivi_predizione(cartella_base: Path, predizione: PredizioneMatching) -> Path:
    """Scrive `<cartella_base>/<modello>/matching/rigioco.json` (sovrascrive il precedente)."""
    destinazione = file_del_rigioco(cartella_base / predizione.modello)
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    destinazione.write_text(predizione.model_dump_json(indent=2) + "\n")
    return destinazione


def scrivi_chiamate(accanto_a: Path, chiamate: Sequence[Mapping[str, Any]]) -> Path:
    """Le misure delle chiamate nella cartella della predizione."""
    destinazione = accanto_a.with_name(NOME_CHIAMATE)
    destinazione.write_text(json.dumps(list(chiamate), indent=2) + "\n")
    return destinazione


def file_del_rigioco(cartella_modello: Path) -> Path:
    return cartella_modello / CARTELLA_MATCHING / NOME_PREDIZIONE


def cartelle_con_rigioco(cartella_base: Path) -> list[Path]:
    """Le cartelle dei modelli in `cartella_base` che hanno un rigioco del matching."""
    return sorted(c for c in cartella_base.glob("*") if file_del_rigioco(c).is_file())


def leggi_predizione(cartella_modello: Path) -> PredizioneMatching:
    """Il rigioco di un modello; `ErroreGolden` che nomina il file se manca o non è valido."""
    file = file_del_rigioco(cartella_modello)
    try:
        return PredizioneMatching.model_validate_json(file.read_text())
    except OSError as e:
        raise ErroreGolden(f"{file}: rigioco del matching non leggibile ({e.strerror})") from e
    except ValidationError as e:
        raise ErroreGolden(
            f"{file}: rigioco del matching non valido ({e.error_count()} errori)"
        ) from e


def url_del_database(opzione: str | None, env: Mapping[str, str]) -> str:
    """L'URL del server Postgres usa e getta: da `--database-url` o da `EVAL_DATABASE_URL`.

    Si accetta solo un host locale (127.0.0.1, localhost, ::1): Supabase e ogni altro host sono
    rifiutati. Il rigioco non scrive in quel database: ne crea uno nuovo sullo stesso server.
    """
    url = opzione or env.get(VARIABILE_DATABASE, "").strip()
    da_dove = f"{OPZIONE_DATABASE} o {VARIABILE_DATABASE}"
    if not url:
        raise ErroreRigioco(
            f"manca l'URL del Postgres usa e getta: usa {da_dove} (avvio del container in "
            "eval/README.md)"
        )
    try:
        host = make_url(url).host
    except ArgumentError:
        raise ErroreRigioco(f"{da_dove}: non è un URL Postgres valido") from None
    if host not in HOST_LOCALI:
        raise ErroreRigioco(
            f"{da_dove}: l'host {host!r} non è locale. Il rigioco gira solo su un Postgres usa "
            f"e getta in locale ({', '.join(sorted(HOST_LOCALI))}), mai su Supabase"
        )
    return url
