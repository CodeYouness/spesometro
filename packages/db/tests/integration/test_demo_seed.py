"""Comando del ripristino dell'account demo (ticket 02 di `account-demo`)."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import date, datetime

import pytest
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.demo.__main__ import main

from packages.db.tests.integration.dati_magazzino import gruppo, prodotto, riga, scontrino, utente

Sql = Callable[..., list]
OGGI = date(2026, 12, 16)
DEMO = uuid.UUID("0de70de7-0000-4000-8000-000000000001")

TABELLE_UTENTE = (
    "exclusion",
    "product_group",
    "product",
    "product_alias",
    "receipt",
    "receipt_line",
    "flyer",
    "offer",
    "inventory_item",
    "shopping_list",
)


@pytest.fixture
def db(migrated, database_url: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("DATABASE_URL", database_url)
    return database_url


def _altro_utente(database_url: str) -> uuid.UUID:
    """Un utente con un gruppo, un prodotto, uno scontrino e una riga."""

    async def run() -> uuid.UUID:
        engine = create_engine(database_url, pool_size=1)
        try:
            fabbrica = create_session_factory(engine)
            uid = await utente(fabbrica)
            gid = await gruppo(fabbrica, uid)
            pid = await prodotto(fabbrica, uid, gid)
            rid = await scontrino(fabbrica, uid, data_ora=datetime(2026, 12, 1, 18))
            await riga(fabbrica, uid, rid, pid)
            return uid
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _conteggi(sql: Sql, uid: uuid.UUID) -> dict[str, int]:
    return {
        t: sql(f"SELECT count(*) AS n FROM {t} WHERE user_id = $1", uid)[0]["n"]
        for t in TABELLE_UTENTE
    }


def _lista_con_checkpoint(sql: Sql, uid: uuid.UUID) -> str:
    """Una `shopping_list` dell'utente con una riga in ognuna delle tabelle del checkpointer."""
    lista = uuid.uuid4()
    sql("INSERT INTO shopping_list (id, user_id) VALUES ($1, $2)", lista, uid)
    thread = str(lista)
    sql(
        "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES ($1, 'c1', '{}')",
        thread,
    )
    sql(
        "INSERT INTO checkpoint_blobs (thread_id, channel, version, type)"
        " VALUES ($1, 'lista', '1', 'json')",
        thread,
    )
    sql(
        "INSERT INTO checkpoint_writes (thread_id, checkpoint_id, task_id, idx, channel, blob)"
        " VALUES ($1, 'c1', 't1', 0, 'lista', '\\x00'::bytea)",
        thread,
    )
    return thread


def _righe_checkpoint(sql: Sql, thread: str) -> int:
    return sum(
        sql(f"SELECT count(*) AS n FROM {t} WHERE thread_id = $1", thread)[0]["n"]
        for t in ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
    )


def _seed(monkeypatch: pytest.MonkeyPatch, *argomenti: str) -> int:
    monkeypatch.setenv("DEMO_USER_ID", str(DEMO))
    return main([str(DEMO), "--oggi", OGGI.isoformat(), *argomenti])


def test_seed_scrive_la_demo_e_non_tocca_l_altro_utente(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    altro = _altro_utente(db)
    prima = _conteggi(sql, altro)
    assert _seed(monkeypatch) == 0
    out = capsys.readouterr().out
    assert "35 gruppi" in out and "gruppi da comprare" in out
    demo = _conteggi(sql, DEMO)
    assert demo["product_group"] == 35 and demo["flyer"] == 3
    assert demo["receipt"] > 20 and demo["receipt_line"] > 300 and demo["offer"] > 30
    assert demo["inventory_item"] == 35
    utente_demo = sql("SELECT * FROM app_user WHERE id = $1", DEMO)[0]
    assert utente_demo["carte_fedelta"] == ["lidl"]
    assert utente_demo["catena_abituale"] is None
    assert utente_demo["insegna_coop"]
    assert tuple(sql("SELECT attributo, tipo FROM exclusion WHERE user_id = $1", DEMO)[0]) == (
        "frutta_a_guscio",
        "allergia",
    )
    # Nessuna riga da rivedere: tutto abbinato e rivisto.
    assert (
        sql(
            "SELECT count(*) AS n FROM receipt_line WHERE user_id = $1"
            " AND (product_id IS NULL OR stato <> 'rivisto' OR fonte <> 'scontrino'"
            " OR fonte_id <> receipt_id)",
            DEMO,
        )[0]["n"]
        == 0
    )
    assert sql("SELECT count(*) AS n FROM job")[0]["n"] == 0
    assert _conteggi(sql, altro) == prima


def test_due_giri_danno_lo_stesso_contenuto(db, sql: Sql, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _seed(monkeypatch) == 0
    primo = _conteggi(sql, DEMO)
    totali = sql("SELECT id, totale FROM receipt WHERE user_id = $1 ORDER BY id", DEMO)
    magazzino = sql(
        "SELECT group_id, livello, tasso_consumo, data_ultimo_acquisto FROM inventory_item"
        " WHERE user_id = $1 ORDER BY group_id",
        DEMO,
    )
    # Il docente ha toccato la demo: una preferenza, una riga tolta, una lista aperta.
    sql("UPDATE app_user SET max_negozi = 1 WHERE id = $1", DEMO)
    sql(
        "DELETE FROM receipt_line WHERE id ="
        " (SELECT id FROM receipt_line WHERE user_id = $1 ORDER BY id LIMIT 1)",
        DEMO,
    )
    thread = _lista_con_checkpoint(sql, DEMO)
    assert _seed(monkeypatch) == 0
    assert _conteggi(sql, DEMO) == primo
    assert sql("SELECT id, totale FROM receipt WHERE user_id = $1 ORDER BY id", DEMO) == totali
    assert (
        sql(
            "SELECT group_id, livello, tasso_consumo, data_ultimo_acquisto FROM inventory_item"
            " WHERE user_id = $1 ORDER BY group_id",
            DEMO,
        )
        == magazzino
    )
    assert sql("SELECT max_negozi FROM app_user WHERE id = $1", DEMO)[0]["max_negozi"] == 2
    assert _righe_checkpoint(sql, thread) == 0


def test_checkpoint_degli_altri_restano(db, sql: Sql, monkeypatch: pytest.MonkeyPatch) -> None:
    altro = _altro_utente(db)
    thread_altro = _lista_con_checkpoint(sql, altro)
    assert _seed(monkeypatch) == 0
    assert _righe_checkpoint(sql, thread_altro) == 3


@pytest.mark.parametrize("demo_user_id", [None, "", str(uuid.uuid4()), "non-un-uuid"])
def test_senza_demo_user_id_giusta_nessuna_scrittura(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys, demo_user_id: str | None
) -> None:
    altro = _altro_utente(db)
    prima = _conteggi(sql, altro)
    if demo_user_id is None:
        monkeypatch.delenv("DEMO_USER_ID", raising=False)
    else:
        monkeypatch.setenv("DEMO_USER_ID", demo_user_id)
    # Anche puntando all'utente esistente: senza la variabile giusta non si cancella nulla.
    assert main([str(altro), "--oggi", OGGI.isoformat()]) != 0
    assert main([str(DEMO), "--oggi", OGGI.isoformat()]) != 0
    assert "DEMO_USER_ID" in capsys.readouterr().err
    assert _conteggi(sql, altro) == prima
    assert sql("SELECT count(*) AS n FROM app_user WHERE id = $1", DEMO)[0]["n"] == 0


def test_account_con_molti_gruppi_estranei_non_si_tocca(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Incidente del 9/12: `DEMO_USER_ID` del `.env` puntava a un account vero."""

    async def run() -> None:
        engine = create_engine(db, pool_size=1)
        try:
            fabbrica = create_session_factory(engine)
            await crea_profilo(fabbrica, DEMO)
            for i in range(11):
                await gruppo(fabbrica, DEMO, nome=f"gruppo vero {i}")
        finally:
            await engine.dispose()

    asyncio.run(run())
    prima = _conteggi(sql, DEMO)
    assert _seed(monkeypatch) == 2
    assert "non sembra l'account demo" in capsys.readouterr().err
    assert _conteggi(sql, DEMO) == prima


def test_pochi_gruppi_estranei_si_riscrive(db, sql: Sql, monkeypatch: pytest.MonkeyPatch) -> None:
    """Qualche scontrino caricato dal vivo sulla demo non blocca il reseed."""
    assert _seed(monkeypatch) == 0

    async def run() -> None:
        engine = create_engine(db, pool_size=1)
        try:
            fabbrica = create_session_factory(engine)
            for i in range(3):
                await gruppo(fabbrica, DEMO, nome=f"dal vivo {i}")
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert _seed(monkeypatch) == 0
    assert _conteggi(sql, DEMO)["product_group"] == 35


def _gruppi_estranei(database_url: str, quanti: int) -> None:
    async def run() -> None:
        engine = create_engine(database_url, pool_size=1)
        try:
            fabbrica = create_session_factory(engine)
            for i in range(quanti):
                await gruppo(fabbrica, DEMO, nome=f"dei docenti {i}")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_molti_estranei_confermati_col_numero_esatto_si_riscrive(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Demo usata da più persone prima della presentazione: il rifiuto dice il numero, e
    ripeterlo è la conferma."""
    assert _seed(monkeypatch) == 0
    _gruppi_estranei(db, 12)
    assert _seed(monkeypatch) == 2
    assert "--conferma-estranei 12" in capsys.readouterr().err
    assert _seed(monkeypatch, "--conferma-estranei", "12") == 0
    assert _conteggi(sql, DEMO)["product_group"] == 35


def test_molti_estranei_con_un_numero_diverso_non_si_tocca(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    assert _seed(monkeypatch) == 0
    _gruppi_estranei(db, 12)
    prima = _conteggi(sql, DEMO)
    assert _seed(monkeypatch, "--conferma-estranei", "11") == 2
    assert "non sembra l'account demo" in capsys.readouterr().err
    assert _conteggi(sql, DEMO) == prima


def test_il_reseed_cancella_i_job_della_demo(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """Quota demo e limiti si contano dai `Job` dell'utente: dopo il reseed ripartono da zero.
    Un caricamento si cancella solo ripetendone il numero."""
    assert _seed(monkeypatch) == 0
    sql(
        "INSERT INTO job (id, user_id, tipo) VALUES ($1, $2, 'estrazione_scontrino')",
        uuid.uuid4(),
        DEMO,
    )
    for argomenti in ([], ["--conferma-caricamenti", "2"]):
        assert _seed(monkeypatch, *argomenti) == 2
        assert "--conferma-caricamenti 1" in capsys.readouterr().err
    assert _seed(monkeypatch, "--conferma-caricamenti", "1") == 0
    assert sql("SELECT count(*) AS n FROM job WHERE user_id = $1", DEMO)[0]["n"] == 0


def test_il_reseed_tiene_le_sessioni_aperte_e_il_blocco(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _seed(monkeypatch) == 0
    sql(
        "INSERT INTO sessione_accesso (impronta, user_id, email, login_at)"
        " VALUES ('i', $1, 'demo@esempio.it', now())",
        DEMO,
    )
    sessione = sql("SELECT * FROM sessione_accesso")
    sql("UPDATE app_user SET bloccato_il = '2026-12-16T10:00Z' WHERE id = $1", DEMO)
    stato = sql("SELECT bloccato_il FROM app_user")

    assert _seed(monkeypatch) == 0

    assert sql("SELECT * FROM sessione_accesso") == sessione
    assert sql("SELECT bloccato_il FROM app_user") == stato


def _collega(sql: Sql, uid: uuid.UUID) -> None:
    sql("INSERT INTO mcp_client (id, nome, redirect_uris) VALUES ('c', 'n', '{}')")
    sql(
        "INSERT INTO mcp_collegamento"
        " (id, user_id, client_id, risorsa, sale, ruotato_il, creato_il)"
        " VALUES ($1, $2, 'c', 'r', 's', now(), now())",
        uuid.uuid4(),
        uid,
    )


def test_un_conto_con_un_assistente_collegato_non_e_la_demo(
    db, sql: Sql, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    assert _seed(monkeypatch) == 0
    _collega(sql, DEMO)

    assert _seed(monkeypatch) == 2

    assert "assistente collegato" in capsys.readouterr().err
    assert sql("SELECT count(*) AS n FROM mcp_collegamento")[0]["n"] == 1
