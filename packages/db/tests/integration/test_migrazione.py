"""Database migrato: ciclo di migrazione, RLS, estensioni e vincoli che respingono davvero."""

import json
import uuid
from collections.abc import Callable

import asyncpg
import pytest
from alembic import command
from alembic.config import Config

Sql = Callable[..., list[asyncpg.Record]]


def test_ciclo_upgrade_downgrade_upgrade_e_check_senza_differenze(alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    command.check(alembic_cfg)  # solleva CommandError se modelli e database divergono


def test_downgrade_base_lascia_il_database_vuoto(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "base")
    tabelle = sql(
        "SELECT tablename FROM pg_tables"
        " WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    assert tabelle == []


def test_rls_abilitata_su_ogni_tabella(migrated: Config, sql: Sql) -> None:
    righe = sql("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname = 'public'")
    senza_rls = [r["tablename"] for r in righe if not r["rowsecurity"]]
    nomi = {r["tablename"] for r in righe}
    assert {
        "app_user",
        "exclusion",
        "product_group",
        "product",
        "product_alias",
        "group_alternative",
        "flyer",
        "offer",
        "receipt",
        "receipt_line",
        "shopping_list",
        "inventory_feedback",
        "chat_conversation",
        "chat_message",
        "mcp_client",
        "mcp_collegamento",
        "catalogo_consegna",
        "sessione_accesso",
        "checkpoint_migrations",
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
    } <= nomi
    assert senza_rls == [] or senza_rls == ["alembic_version"]


def test_downgrade_lascia_pg_trgm(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "base")
    assert sql("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")


def test_downgrade_lascia_vector(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "base")
    assert sql("SELECT 1 FROM pg_extension WHERE extname = 'vector'")


def test_vector_attiva_nello_schema_extensions(migrated: Config, sql: Sql) -> None:
    righe = sql(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace"
        " WHERE e.extname = 'vector'"
    )
    assert [r["nspname"] for r in righe] == ["extensions"]


def test_la_0011_aggiunge_lo_stato_del_conto_nullo(alembic_cfg: Config, sql: Sql) -> None:
    command.upgrade(alembic_cfg, "0010")
    sql("INSERT INTO app_user (id) VALUES (gen_random_uuid())")
    command.upgrade(alembic_cfg, "0011")
    [riga] = sql("SELECT bloccato_il, eliminazione_chiesta_il FROM app_user")
    assert (riga["bloccato_il"], riga["eliminazione_chiesta_il"]) == (None, None)
    command.downgrade(alembic_cfg, "0010")
    assert sql("SELECT count(*) AS n FROM app_user")[0]["n"] == 1


def test_la_0012_aggiunge_solo_i_tre_indici_su_job(alembic_cfg: Config, sql: Sql) -> None:
    indici = "SELECT indexname FROM pg_indexes WHERE tablename = 'job' ORDER BY indexname"
    command.upgrade(alembic_cfg, "0011")
    prima = {r["indexname"] for r in sql(indici)}
    command.upgrade(alembic_cfg, "0012")
    assert {r["indexname"] for r in sql(indici)} - prima == {
        "ix_job_da_prendere",
        "ix_job_in_corso",
        "ix_job_user_id_creato_il",
    }
    command.downgrade(alembic_cfg, "0011")
    assert {r["indexname"] for r in sql(indici)} == prima


def test_downgrade_a_0009_toglie_le_sessioni(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "0009")
    tabelle = {r["tablename"] for r in sql("SELECT tablename FROM pg_tables")}
    assert "sessione_accesso" not in tabelle
    assert "mcp_collegamento" in tabelle


def test_downgrade_a_0008_toglie_connettore_e_catalogo(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "0008")
    tabelle = {r["tablename"] for r in sql("SELECT tablename FROM pg_tables")}
    assert not {"mcp_client", "mcp_collegamento", "catalogo_consegna"} & tabelle


def test_downgrade_a_0007_toglie_chat_ed_embedding(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "0007")
    tabelle = {r["tablename"] for r in sql("SELECT tablename FROM pg_tables")}
    assert not {"chat_conversation", "chat_message"} & tabelle
    assert not sql(
        "SELECT 1 FROM information_schema.columns"
        " WHERE table_name = 'offer' AND column_name = 'embedding'"
    )
    command.upgrade(migrated, "head")


SCHEMA_PG_TRGM = (
    "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace"
    " WHERE e.extname = 'pg_trgm'"
)


def test_pg_trgm_attiva_nello_schema_extensions(migrated: Config, sql: Sql) -> None:
    # L'advisor di Supabase segnala le estensioni in `public` (lint 0014).
    assert [r["nspname"] for r in sql(SCHEMA_PG_TRGM)] == ["extensions"]


def test_upgrade_sposta_pg_trgm_lasciata_in_public(alembic_cfg: Config, sql: Sql) -> None:
    # Il downgrade non toglie l'estensione: se una versione precedente l'ha messa in `public`,
    # l'upgrade la porta in `extensions`.
    sql("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    command.upgrade(alembic_cfg, "head")
    assert [r["nspname"] for r in sql(SCHEMA_PG_TRGM)] == ["extensions"]


def _nuovo_utente(sql: Sql) -> uuid.UUID:
    uid = uuid.uuid4()
    sql("INSERT INTO app_user (id) VALUES ($1)", uid)
    return uid


def test_seconda_esclusione_con_lo_stesso_attributo_respinta(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    sql("INSERT INTO exclusion (user_id, attributo, tipo) VALUES ($1, 'glutine', 'dieta')", uid)
    with pytest.raises(asyncpg.UniqueViolationError):
        sql(
            "INSERT INTO exclusion (user_id, attributo, tipo) VALUES ($1, 'glutine', 'allergia')",
            uid,
        )


def test_attributo_o_tipo_fuori_dall_insieme_respinti(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    with pytest.raises(asyncpg.CheckViolationError):
        sql("INSERT INTO exclusion (user_id, attributo, tipo) VALUES ($1, 'noci', 'dieta')", uid)
    with pytest.raises(asyncpg.CheckViolationError):
        sql("INSERT INTO exclusion (user_id, attributo, tipo) VALUES ($1, 'glutine', 'gusto')", uid)


def test_catena_fuori_dall_insieme_respinta_su_user(migrated: Config, sql: Sql) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        sql("INSERT INTO app_user (id, carte_fedelta) VALUES ($1, ARRAY['conad'])", uuid.uuid4())
    with pytest.raises(asyncpg.CheckViolationError):
        sql("INSERT INTO app_user (id, catena_abituale) VALUES ($1, 'conad')", uuid.uuid4())


def test_preferenze_di_default(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    riga = sql(
        "SELECT risparmio_minimo_per_negozio, max_negozi, carte_fedelta"
        " FROM app_user WHERE id = $1",
        uid,
    )[0]
    assert float(riga["risparmio_minimo_per_negozio"]) == 5.0
    assert riga["max_negozi"] == 2
    assert riga["carte_fedelta"] == []


def test_cancellando_l_utente_spariscono_le_sue_righe(migrated: Config, sql: Sql) -> None:
    uid, altro = _nuovo_utente(sql), _nuovo_utente(sql)
    for u in (uid, altro):
        sql("INSERT INTO exclusion (user_id, attributo, tipo) VALUES ($1, 'carne', 'dieta')", u)
    sql("DELETE FROM app_user WHERE id = $1", uid)
    rimaste = sql("SELECT user_id FROM exclusion")
    assert [r["user_id"] for r in rimaste] == [altro]


def _nuovo_gruppo(sql: Sql, uid: uuid.UUID) -> uuid.UUID:
    gid = uuid.uuid4()
    sql(
        "INSERT INTO product_group (id, user_id, nome, unita_base, tipo_durata)"
        " VALUES ($1, $2, 'latte', 'L', 'scadenza_reale')",
        gid,
        uid,
    )
    return gid


def _nuovo_prodotto(sql: Sql, uid: uuid.UUID, gid: uuid.UUID | None = None) -> uuid.UUID:
    pid = uuid.uuid4()
    sql(
        "INSERT INTO product (id, user_id, nome, group_id, unita_di_vendita, fonte)"
        " VALUES ($1, $2, 'latte ps', $3, 'pezzo', 'umano')",
        pid,
        uid,
        gid,
    )
    return pid


_ALIAS = (
    "INSERT INTO product_alias (id, user_id, testo_grezzo, testo_normalizzato, catena,"
    " product_id, fonte, stato) VALUES ($1, $2, 'LATTE PS', 'latte ps', 'lidl', $3,"
    " 'scontrino', $4)"
)


def test_alias_senza_testo_normalizzato_respinto(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    pid = _nuovo_prodotto(sql, uid)
    with pytest.raises(asyncpg.NotNullViolationError):
        sql(
            "INSERT INTO product_alias (id, user_id, testo_grezzo, catena, product_id, fonte)"
            " VALUES ($1, $2, 'LATTE PS', 'lidl', $3, 'scontrino')",
            uuid.uuid4(),
            uid,
            pid,
        )


def test_riga_e_prodotto_nuovi_non_sono_non_prodotto_ne_a_dimensione_stimata(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    pid = _nuovo_prodotto(sql, uid)
    rid = _scontrino_di(sql, uid)
    sql(
        "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo, fonte)"
        " VALUES ($1, $2, $3, 'SHOPPER', 1, 0.10, 'scontrino')",
        uuid.uuid4(),
        uid,
        rid,
    )
    letta = sql("SELECT non_prodotto, prodotto_forzato FROM receipt_line")[0]
    assert (letta["non_prodotto"], letta["prodotto_forzato"]) == (False, False)
    riga = sql("SELECT dimensione_stimata FROM product WHERE id = $1", pid)[0]
    assert riga["dimensione_stimata"] is False


def test_catalogo_con_prodotto_senza_gruppo_e_con_gruppo(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    _nuovo_prodotto(sql, uid)
    _nuovo_prodotto(sql, uid, _nuovo_gruppo(sql, uid))


def test_secondo_alias_non_rifiutato_respinto(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    pid = _nuovo_prodotto(sql, uid)
    sql(_ALIAS, uuid.uuid4(), uid, pid, "auto")
    with pytest.raises(asyncpg.UniqueViolationError):
        sql(_ALIAS, uuid.uuid4(), uid, pid, "rivisto")


def test_secondo_alias_accettato_se_il_primo_e_rifiutato(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    pid = _nuovo_prodotto(sql, uid)
    sql(_ALIAS, uuid.uuid4(), uid, pid, "rifiutato")
    sql(_ALIAS, uuid.uuid4(), uid, pid, "auto")


def test_alternativa_di_un_gruppo_con_se_stesso_respinta(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(
            "INSERT INTO group_alternative (id, user_id, group_a, group_b, fonte)"
            " VALUES ($1, $2, $3, $3, 'umano')",
            uuid.uuid4(),
            uid,
            gid,
        )


def test_alternativa_orientata_unica_ma_il_verso_opposto_e_ammesso(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    a, b = _nuovo_gruppo(sql, uid), _nuovo_gruppo(sql, uid)
    ins = (
        "INSERT INTO group_alternative (id, user_id, group_a, group_b, fonte)"
        " VALUES ($1, $2, $3, $4, 'umano')"
    )
    sql(ins, uuid.uuid4(), uid, a, b)
    sql(ins, uuid.uuid4(), uid, b, a)
    with pytest.raises(asyncpg.UniqueViolationError):
        sql(ins, uuid.uuid4(), uid, a, b)


def test_attributo_del_prodotto_fuori_dall_insieme_respinto(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(
            "INSERT INTO product (id, user_id, nome, unita_di_vendita, attributi, fonte)"
            " VALUES ($1, $2, 'x', 'pezzo', ARRAY['noci'], 'umano')",
            uuid.uuid4(),
            uid,
        )


def test_confidenza_fuori_da_0_1_respinta(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(
            "INSERT INTO product (id, user_id, nome, unita_di_vendita, fonte, confidenza)"
            " VALUES ($1, $2, 'x', 'pezzo', 'umano', 1.5)",
            uuid.uuid4(),
            uid,
        )


def test_cancellando_l_utente_spariscono_catalogo_e_alias(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    pid = _nuovo_prodotto(sql, uid, _nuovo_gruppo(sql, uid))
    sql(_ALIAS, uuid.uuid4(), uid, pid, "auto")
    sql("DELETE FROM app_user WHERE id = $1", uid)
    for tabella in ("product_group", "product", "product_alias"):
        assert sql(f"SELECT 1 FROM {tabella}") == []


_FLYER = (
    "INSERT INTO flyer (id, user_id, catena, validita_da, validita_a, tipo, sha256)"
    " VALUES ($1, $2, 'lidl', '2026-11-16', '2026-11-22', 'settimanale', $3)"
)
_RECEIPT = (
    "INSERT INTO receipt (id, user_id, data_ora, catena, totale)"
    " VALUES ($1, $2, '2026-11-18 17:42:00', $3, 5.34)"
)


def test_secondo_volantino_con_lo_stesso_sha256_respinto_per_lo_stesso_utente(
    migrated: Config, sql: Sql
) -> None:
    uid, altro = _nuovo_utente(sql), _nuovo_utente(sql)
    sql(_FLYER, uuid.uuid4(), uid, "abc")
    with pytest.raises(asyncpg.UniqueViolationError):
        sql(_FLYER, uuid.uuid4(), uid, "abc")
    sql(_FLYER, uuid.uuid4(), altro, "abc")  # un altro utente può avere lo stesso file


def test_tipo_di_volantino_fuori_dall_insieme_respinto(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(_FLYER.replace("'settimanale'", "'mensile'"), uuid.uuid4(), uid, "abc")


def test_secondo_scontrino_con_la_stessa_chiave_naturale_respinto(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    sql(_RECEIPT, uuid.uuid4(), uid, "lidl")
    with pytest.raises(asyncpg.UniqueViolationError):
        sql(_RECEIPT, uuid.uuid4(), uid, "lidl")
    sql(_RECEIPT, uuid.uuid4(), uid, "coop")  # catena diversa: scontrino diverso


def test_scontrino_di_catena_altra_accettato(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    sql(_RECEIPT, uuid.uuid4(), uid, "altra")
    with pytest.raises(asyncpg.CheckViolationError):
        sql(_RECEIPT, uuid.uuid4(), uid, "conad")


def test_offerta_e_riga_di_scontrino_con_provenienza_e_numeri_esatti(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    fid, rid = uuid.uuid4(), uuid.uuid4()
    sql(_FLYER, fid, uid, "abc")
    sql(_RECEIPT, rid, uid, "lidl")
    sql(
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, prezzo_unitario, unita, fonte)"
        " VALUES ($1, $2, $3, 'LATTE 1L', 0.8900, 'L', 'volantino')",
        uuid.uuid4(),
        uid,
        fid,
    )
    sql(
        "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo, fonte)"
        " VALUES ($1, $2, $3, 'BANANE', 1.234, 2.58, 'scontrino')",
        uuid.uuid4(),
        uid,
        rid,
    )
    riga = sql("SELECT quantita, sconto, stato FROM receipt_line")[0]
    assert str(riga["quantita"]) == "1.234"
    assert riga["sconto"] == 0
    assert riga["stato"] == "auto"
    assert sql("SELECT condizione FROM offer")[0]["condizione"] == "nessuna"


def test_condizione_o_unita_dell_offerta_fuori_dall_insieme_respinte(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    fid = uuid.uuid4()
    sql(_FLYER, fid, uid, "abc")
    ins = (
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, condizione, unita, fonte)"
        " VALUES ($1, $2, $3, 'x', $4, $5, 'volantino')"
    )
    with pytest.raises(asyncpg.CheckViolationError):
        sql(ins, uuid.uuid4(), uid, fid, "sconto_famiglia", "kg")
    with pytest.raises(asyncpg.CheckViolationError):
        sql(ins, uuid.uuid4(), uid, fid, "nessuna", "etto")


def test_cancellando_volantino_e_scontrino_spariscono_le_righe_ma_non_il_prodotto(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    pid = _nuovo_prodotto(sql, uid)
    fid, rid = uuid.uuid4(), uuid.uuid4()
    sql(_FLYER, fid, uid, "abc")
    sql(_RECEIPT, rid, uid, "lidl")
    sql(
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, product_id, fonte)"
        " VALUES ($1, $2, $3, 'x', $4, 'volantino')",
        uuid.uuid4(),
        uid,
        fid,
        pid,
    )
    sql(
        "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo, fonte,"
        " product_id) VALUES ($1, $2, $3, 'x', 1, 1, 'scontrino', $4)",
        uuid.uuid4(),
        uid,
        rid,
        pid,
    )
    sql("DELETE FROM flyer WHERE id = $1", fid)
    sql("DELETE FROM receipt WHERE id = $1", rid)
    assert sql("SELECT 1 FROM offer") == []
    assert sql("SELECT 1 FROM receipt_line") == []
    assert sql("SELECT 1 FROM product WHERE id = $1", pid)


_INVENTARIO = (
    "INSERT INTO inventory_item (id, user_id, group_id, livello, livello_confidenza)"
    " VALUES ($1, $2, $3, $4, $5)"
)


def test_secondo_inventory_item_per_lo_stesso_gruppo_e_utente_respinto(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    sql(_INVENTARIO, uuid.uuid4(), uid, gid, 0, "bassa")
    with pytest.raises(asyncpg.UniqueViolationError):
        sql(_INVENTARIO, uuid.uuid4(), uid, gid, 1, "media")
    altro = _nuovo_utente(sql)
    sql(_INVENTARIO, uuid.uuid4(), altro, _nuovo_gruppo(sql, altro), 0, "bassa")


def test_livello_o_livello_confidenza_fuori_dall_insieme_respinti(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(_INVENTARIO, uuid.uuid4(), uid, gid, 3, "bassa")
    with pytest.raises(asyncpg.CheckViolationError):
        sql(_INVENTARIO, uuid.uuid4(), uid, gid, -1, "bassa")
    with pytest.raises(asyncpg.CheckViolationError):
        sql(_INVENTARIO, uuid.uuid4(), uid, gid, 2, "altissima")


def test_inventory_item_con_default_e_quantita_esatte(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    sql(
        "INSERT INTO inventory_item (id, user_id, group_id, quantita_ultimo_acquisto, livello,"
        " livello_confidenza) VALUES ($1, $2, $3, 6.000, 1, 'media')",
        uuid.uuid4(),
        uid,
        gid,
    )
    riga = sql("SELECT * FROM inventory_item")[0]
    assert riga["tasso_consumo"] is None
    assert riga["probabilmente_finito"] is False
    assert str(riga["quantita_ultimo_acquisto"]) == "6.000"


def test_job_nuovo_e_pending_senza_tentativi_e_stato_fuori_dall_insieme_respinto(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    sql(
        "INSERT INTO job (id, user_id, tipo, payload) VALUES ($1, $2, 'ricalcolo_notturno',"
        " '{\"x\": 1}'::jsonb)",
        uuid.uuid4(),
        uid,
    )
    riga = sql("SELECT * FROM job")[0]
    assert (riga["stato"], riga["tentativi"], riga["lease_scade_il"]) == ("pending", 0, None)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(
            "INSERT INTO job (id, user_id, tipo, stato) VALUES ($1, $2, 'x', 'cancelled')",
            uuid.uuid4(),
            uid,
        )


def test_job_nuovo_senza_risultato_ne_errore_e_con_istante_di_creazione(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    sql("INSERT INTO job (id, user_id, tipo) VALUES ($1, $2, 'x')", uuid.uuid4(), uid)
    riga = sql("SELECT risultato, errore, creato_il FROM job")[0]
    assert (riga["risultato"], riga["errore"]) == (None, None)
    assert riga["creato_il"] is not None
    assert riga["creato_il"].tzinfo is not None


def test_scontrino_inserito_senza_sconti_di_scontrino_ha_una_lista_vuota(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    sql(_RECEIPT, uuid.uuid4(), uid, "lidl")
    # asyncpg restituisce il JSONB come testo.
    assert json.loads(sql("SELECT sconti_scontrino FROM receipt")[0]["sconti_scontrino"]) == []


def test_cancellando_l_utente_spariscono_magazzino_e_job(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    sql(_INVENTARIO, uuid.uuid4(), uid, _nuovo_gruppo(sql, uid), 0, "bassa")
    sql("INSERT INTO job (id, user_id, tipo) VALUES ($1, $2, 'x')", uuid.uuid4(), uid)
    sql("DELETE FROM app_user WHERE id = $1", uid)
    assert sql("SELECT 1 FROM inventory_item") == []
    assert sql("SELECT 1 FROM job") == []


def _altro_prodotto_e_gruppo(sql: Sql) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    a, b = _nuovo_utente(sql), _nuovo_utente(sql)
    return a, b, _nuovo_gruppo(sql, b), _nuovo_prodotto(sql, b)


def test_riga_di_un_utente_non_puo_puntare_al_catalogo_di_un_altro(
    migrated: Config, sql: Sql
) -> None:
    a, b, gruppo_b, prodotto_b = _altro_prodotto_e_gruppo(sql)
    gruppo_a, fid, rid = _nuovo_gruppo(sql, a), uuid.uuid4(), uuid.uuid4()
    sql(_FLYER, fid, b, "abc")
    sql(_RECEIPT, rid, b, "lidl")
    violazioni = [
        (
            "INSERT INTO product (id, user_id, nome, group_id, unita_di_vendita, fonte)"
            " VALUES ($1, $2, 'x', $3, 'pezzo', 'umano')",
            (uuid.uuid4(), a, gruppo_b),
        ),
        (_ALIAS, (uuid.uuid4(), a, prodotto_b, "auto")),
        (
            "INSERT INTO group_alternative (id, user_id, group_a, group_b, fonte)"
            " VALUES ($1, $2, $3, $4, 'umano')",
            (uuid.uuid4(), a, gruppo_a, gruppo_b),
        ),
        (
            "INSERT INTO group_alternative (id, user_id, group_a, group_b, fonte)"
            " VALUES ($1, $2, $3, $4, 'umano')",
            (uuid.uuid4(), a, gruppo_b, gruppo_a),
        ),
        (
            "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, fonte)"
            " VALUES ($1, $2, $3, 'x', 'volantino')",
            (uuid.uuid4(), a, fid),
        ),
        (
            "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, product_id, fonte)"
            " VALUES ($1, $2, $3, 'x', $4, 'volantino')",
            (uuid.uuid4(), a, _flyer_di(sql, a), prodotto_b),
        ),
        (
            "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo,"
            " fonte) VALUES ($1, $2, $3, 'x', 1, 1, 'scontrino')",
            (uuid.uuid4(), a, rid),
        ),
        (
            "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo,"
            " fonte, product_id) VALUES ($1, $2, $3, 'x', 1, 1, 'scontrino', $4)",
            (uuid.uuid4(), a, _scontrino_di(sql, a), prodotto_b),
        ),
        (_INVENTARIO, (uuid.uuid4(), a, gruppo_b, 1, "alta")),
    ]
    for query, args in violazioni:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            sql(query, *args)


def _flyer_di(sql: Sql, uid: uuid.UUID) -> uuid.UUID:
    fid = uuid.uuid4()
    sql(_FLYER, fid, uid, uuid.uuid4().hex)
    return fid


def _scontrino_di(sql: Sql, uid: uuid.UUID) -> uuid.UUID:
    rid = uuid.uuid4()
    sql(_RECEIPT, rid, uid, "lidl")
    return rid


def test_cancellando_gruppo_o_prodotto_si_annulla_solo_il_riferimento(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    pid = _nuovo_prodotto(sql, uid, gid)
    fid, rid = _flyer_di(sql, uid), _scontrino_di(sql, uid)
    sql(
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, product_id, fonte)"
        " VALUES ($1, $2, $3, 'x', $4, 'volantino')",
        uuid.uuid4(),
        uid,
        fid,
        pid,
    )
    sql(
        "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo, fonte,"
        " product_id) VALUES ($1, $2, $3, 'x', 1, 1, 'scontrino', $4)",
        uuid.uuid4(),
        uid,
        rid,
        pid,
    )
    sql("DELETE FROM product_group WHERE id = $1", gid)
    prodotto = sql("SELECT user_id, group_id FROM product WHERE id = $1", pid)[0]
    assert prodotto["user_id"] == uid
    assert prodotto["group_id"] is None
    sql("DELETE FROM product WHERE id = $1", pid)
    for tabella in ("offer", "receipt_line"):
        riga = sql(f"SELECT user_id, product_id FROM {tabella}")[0]
        assert riga["user_id"] == uid
        assert riga["product_id"] is None


def test_quantita_della_riga_non_positiva_respinta(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    rid = _scontrino_di(sql, uid)
    ins = (
        "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo, fonte)"
        " VALUES ($1, $2, $3, 'x', $4::numeric, 1, 'scontrino')"
    )
    for quantita in ("0", "-1"):
        with pytest.raises(asyncpg.CheckViolationError):
            sql(ins, uuid.uuid4(), uid, rid, quantita)
    sql(ins, uuid.uuid4(), uid, rid, "0.250")


def test_dimensione_base_non_positiva_respinta_ma_puo_mancare(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    ins = (
        "INSERT INTO product (id, user_id, nome, unita_di_vendita, dimensione_base, fonte)"
        " VALUES ($1, $2, 'x', 'pezzo', $3::numeric, 'umano')"
    )
    for dimensione in ("0", "-1"):
        with pytest.raises(asyncpg.CheckViolationError):
            sql(ins, uuid.uuid4(), uid, dimensione)
    sql(ins, uuid.uuid4(), uid, None)
    sql(ins, uuid.uuid4(), uid, "6")


def _offerta_con_gruppo(sql: Sql) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Utente, gruppo e offerta abbinata al gruppo (0004)."""
    uid, gid, fid, oid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sql("INSERT INTO app_user (id) VALUES ($1)", uid)
    sql(
        "INSERT INTO product_group (id, user_id, nome, unita_base, tipo_durata)"
        " VALUES ($1, $2, 'latte', 'L', 'durata_stimata')",
        gid,
        uid,
    )
    sql(
        "INSERT INTO flyer (id, user_id, catena, validita_da, validita_a, tipo, sha256)"
        " VALUES ($1, $2, 'lidl', '2026-12-01', '2026-12-07', 'settimanale', 'x')",
        fid,
        uid,
    )
    sql(
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, group_id, gruppo_rifiutato_id,"
        " marca, confezione_quantita, confezione_unita, fonte)"
        " VALUES ($1, $2, $3, 'latte', $4, $4, 'Milbona', 1.5, 'L', 'volantino')",
        oid,
        uid,
        fid,
        gid,
    )
    return uid, gid, oid


def test_gruppo_eliminato_lascia_l_offerta_senza_gruppo(migrated: Config, sql: Sql) -> None:
    _, gid, oid = _offerta_con_gruppo(sql)
    sql("DELETE FROM product_group WHERE id = $1", gid)
    [riga] = sql("SELECT group_id, gruppo_rifiutato_id, marca FROM offer WHERE id = $1", oid)
    assert (riga["group_id"], riga["gruppo_rifiutato_id"], riga["marca"]) == (None, None, "Milbona")


def test_offerta_non_puo_puntare_al_gruppo_di_un_altro_utente(migrated: Config, sql: Sql) -> None:
    _, _, oid = _offerta_con_gruppo(sql)
    _, altro_gruppo, _ = _offerta_con_gruppo(sql)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        sql("UPDATE offer SET group_id = $1 WHERE id = $2", altro_gruppo, oid)


def test_confezione_dell_offerta_fuori_dall_insieme_respinta(migrated: Config, sql: Sql) -> None:
    _, _, oid = _offerta_con_gruppo(sql)
    with pytest.raises(asyncpg.CheckViolationError):
        sql("UPDATE offer SET confezione_unita = 'g' WHERE id = $1", oid)
    with pytest.raises(asyncpg.CheckViolationError):
        sql("UPDATE offer SET confezione_quantita = 0 WHERE id = $1", oid)


def test_preferenze_della_scorta_con_default_e_vincoli(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    riga = sql("SELECT scorta_sconto_minimo, scorta_budget FROM app_user WHERE id = $1", uid)[0]
    assert (str(riga["scorta_sconto_minimo"]), str(riga["scorta_budget"])) == ("0.20", "15.00")
    for colonna, valore in (("scorta_sconto_minimo", "1"), ("scorta_budget", "-1")):
        with pytest.raises(asyncpg.CheckViolationError):
            sql(f"UPDATE app_user SET {colonna} = {valore} WHERE id = $1", uid)


def test_checkpoint_migrations_complete(migrated: Config, sql: Sql) -> None:
    # `setup()` del checkpointer parte dalla versione successiva alla massima: nulla da fare.
    assert [r["v"] for r in sql("SELECT v FROM checkpoint_migrations ORDER BY v")] == list(
        range(10)
    )


def test_stato_della_lista_vincolato(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(
            "INSERT INTO shopping_list (id, user_id, stato) VALUES ($1, $2, 'boh')",
            uuid.uuid4(),
            uid,
        )


_FEEDBACK = (
    "INSERT INTO inventory_feedback (id, user_id, group_id, giorno, tipo)"
    " VALUES ($1, $2, $3, '2026-12-06', $4)"
)


def test_downgrade_a_0006_toglie_feedback_e_date_e_upgrade_le_riporta(
    migrated: Config, sql: Sql
) -> None:
    colonne = (
        "SELECT table_name, column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND column_name IN"
        " ('non_lo_compro_piu_dal', 'finito_il', 'in_casa_fino_al')"
    )
    tabella = "SELECT 1 FROM pg_tables WHERE tablename = 'inventory_feedback'"
    command.downgrade(migrated, "0006")
    assert sql(tabella) == []
    assert sql(colonne) == []
    command.upgrade(migrated, "head")
    assert sql(tabella)
    assert {(r["table_name"], r["column_name"]) for r in sql(colonne)} == {
        ("product_group", "non_lo_compro_piu_dal"),
        ("inventory_item", "finito_il"),
        ("inventory_item", "in_casa_fino_al"),
    }
    command.check(migrated)


def test_feedback_con_tipo_vincolato_e_istante_di_creazione(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    sql(_FEEDBACK, uuid.uuid4(), uid, gid, "ne_ho_ancora")
    sql(_FEEDBACK, uuid.uuid4(), uid, gid, "finito")  # più feedback nello stesso giorno ammessi
    assert all(r["creato_il"] is not None for r in sql("SELECT creato_il FROM inventory_feedback"))
    with pytest.raises(asyncpg.CheckViolationError):
        sql(_FEEDBACK, uuid.uuid4(), uid, gid, "boh")


def test_feedback_non_puo_puntare_al_gruppo_di_un_altro_utente(migrated: Config, sql: Sql) -> None:
    a, b = _nuovo_utente(sql), _nuovo_utente(sql)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        sql(_FEEDBACK, uuid.uuid4(), a, _nuovo_gruppo(sql, b), "finito")


def test_feedback_cade_col_gruppo_e_con_l_utente(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    gid, altro = _nuovo_gruppo(sql, uid), _nuovo_gruppo(sql, uid)
    sql(_FEEDBACK, uuid.uuid4(), uid, gid, "finito")
    sql(_FEEDBACK, uuid.uuid4(), uid, altro, "finito")
    sql("DELETE FROM product_group WHERE id = $1", gid)
    assert [r["group_id"] for r in sql("SELECT group_id FROM inventory_feedback")] == [altro]
    sql("DELETE FROM app_user WHERE id = $1", uid)
    assert sql("SELECT 1 FROM inventory_feedback") == []


def test_date_di_non_lo_compro_piu_e_del_lotto_nulle_di_default(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    gid = _nuovo_gruppo(sql, uid)
    sql(_INVENTARIO, uuid.uuid4(), uid, gid, 0, "bassa")
    riga = sql("SELECT finito_il, in_casa_fino_al FROM inventory_item")[0]
    assert (riga["finito_il"], riga["in_casa_fino_al"]) == (None, None)
    gruppo = sql("SELECT non_lo_compro_piu_dal FROM product_group WHERE id = $1", gid)[0]
    assert gruppo["non_lo_compro_piu_dal"] is None


def _conversazione(sql: Sql, uid: uuid.UUID, *, archiviata: bool = False) -> uuid.UUID:
    return sql(
        "INSERT INTO chat_conversation (id, user_id, archiviata_il)"
        " VALUES ($1, $2, CASE WHEN $3 THEN now() END) RETURNING id",
        uuid.uuid4(),
        uid,
        archiviata,
    )[0]["id"]


def test_una_sola_conversazione_aperta_per_utente(migrated: Config, sql: Sql) -> None:
    uid, altro = _nuovo_utente(sql), _nuovo_utente(sql)
    _conversazione(sql, uid)
    _conversazione(sql, uid, archiviata=True)
    _conversazione(sql, uid, archiviata=True)
    _conversazione(sql, altro)
    with pytest.raises(asyncpg.UniqueViolationError):
        _conversazione(sql, uid)


def test_messaggio_su_conversazione_di_un_altro_utente_respinto(migrated: Config, sql: Sql) -> None:
    uid, altro = _nuovo_utente(sql), _nuovo_utente(sql)
    conversazione = _conversazione(sql, altro)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        sql(
            "INSERT INTO chat_message (id, user_id, conversation_id, ruolo, testo)"
            " VALUES ($1, $2, $3, 'utente', 'ciao')",
            uuid.uuid4(),
            uid,
            conversazione,
        )


def test_ruolo_del_messaggio_fuori_dall_insieme_respinto(migrated: Config, sql: Sql) -> None:
    uid = _nuovo_utente(sql)
    conversazione = _conversazione(sql, uid)
    with pytest.raises(asyncpg.CheckViolationError):
        sql(
            "INSERT INTO chat_message (id, user_id, conversation_id, ruolo, testo)"
            " VALUES ($1, $2, $3, 'sistema', 'ciao')",
            uuid.uuid4(),
            uid,
            conversazione,
        )


def test_cancellazione_dell_utente_porta_via_conversazioni_e_messaggi(
    migrated: Config, sql: Sql
) -> None:
    uid = _nuovo_utente(sql)
    conversazione = _conversazione(sql, uid)
    sql(
        "INSERT INTO chat_message (id, user_id, conversation_id, ruolo, testo, fonti, costo_usd)"
        " VALUES ($1, $2, $3, 'assistente', 'ok', '[]'::jsonb, 0.0012)",
        uuid.uuid4(),
        uid,
        conversazione,
    )
    sql("DELETE FROM app_user WHERE id = $1", uid)
    assert sql("SELECT 1 FROM chat_conversation") == []
    assert sql("SELECT 1 FROM chat_message") == []


def test_embedding_dell_offerta_a_1024_dimensioni(migrated: Config, sql: Sql) -> None:
    riga = sql(
        "SELECT format_type(atttypid, atttypmod) AS tipo FROM pg_attribute"
        " WHERE attrelid = 'offer'::regclass AND attname = 'embedding'"
    )
    assert riga[0]["tipo"] == "extensions.vector(1024)"
