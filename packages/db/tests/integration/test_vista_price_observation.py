"""La vista `price_observation`: l'unico punto da cui i prezzi unitari escono (ADR 0006)."""

import uuid
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

import asyncpg
from alembic import command
from alembic.config import Config

Sql = Callable[..., list[asyncpg.Record]]

COLONNE = [
    "user_id",
    "group_id",
    "product_id",
    "catena",
    "data",
    "prezzo_unitario",
    "fonte",
    "promo",
]


def _utente_e_gruppo(sql: Sql, unita_base: str) -> tuple[uuid.UUID, uuid.UUID]:
    uid, gid = uuid.uuid4(), uuid.uuid4()
    sql("INSERT INTO app_user (id) VALUES ($1)", uid)
    sql(
        "INSERT INTO product_group (id, user_id, nome, unita_base, tipo_durata)"
        " VALUES ($1, $2, 'g', $3, 'non_deperibile')",
        gid,
        uid,
        unita_base,
    )
    return uid, gid


def _prodotto(
    sql: Sql,
    uid: uuid.UUID,
    gid: uuid.UUID | None,
    *,
    vendita: str = "pezzo",
    dimensione_base: str | None = "1",
    unita_base: str = "L",
    stato: str = "auto",
) -> uuid.UUID:
    pid = uuid.uuid4()
    sql(
        "INSERT INTO product (id, user_id, nome, group_id, unita_di_vendita, dimensione_base,"
        " unita_base, fonte, stato) VALUES ($1, $2, 'p', $3, $4, $5::numeric, $6, 'scontrino', $7)",
        pid,
        uid,
        gid,
        vendita,
        dimensione_base,
        unita_base,
        stato,
    )
    return pid


def _riga_scontrino(
    sql: Sql,
    uid: uuid.UUID,
    pid: uuid.UUID,
    quantita: str,
    prezzo: str,
    *,
    sconto: str = "0",
    minuto: int = 30,
    stato: str = "auto",
) -> None:
    rid = uuid.uuid4()
    sql(
        "INSERT INTO receipt (id, user_id, data_ora, catena, totale)"
        " VALUES ($1, $2, $3, 'lidl', $4::numeric)",
        rid,
        uid,
        datetime(2026, 11, 10, 18, minuto),
        prezzo,
    )
    sql(
        "INSERT INTO receipt_line (id, user_id, receipt_id, testo_grezzo, quantita, prezzo,"
        " sconto, product_id, fonte, stato)"
        " VALUES ($1, $2, $3, 'riga', $4::numeric, $5::numeric, $6::numeric, $7, 'scontrino', $8)",
        uuid.uuid4(),
        uid,
        rid,
        quantita,
        prezzo,
        sconto,
        pid,
        stato,
    )


def _offerta(
    sql: Sql,
    uid: uuid.UUID,
    gid: uuid.UUID | None,
    tipo: str,
    *,
    stato: str = "auto",
    pid: uuid.UUID | None = None,
    prezzo_unitario: str | None = "1.2500",
) -> None:
    """Un'offerta abbinata al gruppo `gid` (ADR 0023); il prodotto solo se dato."""
    fid = uuid.uuid4()
    sql(
        "INSERT INTO flyer (id, user_id, catena, validita_da, validita_a, tipo, sha256)"
        " VALUES ($1, $2, 'eurospin', $3, $4, $5, $6)",
        fid,
        uid,
        date(2026, 11, 16),
        date(2026, 11, 22),
        tipo,
        uuid.uuid4().hex,
    )
    sql(
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, product_id, group_id,"
        " prezzo_unitario, fonte, stato)"
        " VALUES ($1, $2, $3, 'offerta', $4, $5, $6::numeric, 'volantino', $7)",
        uuid.uuid4(),
        uid,
        fid,
        pid,
        gid,
        prezzo_unitario,
        stato,
    )


def _osservazioni(sql: Sql, uid: uuid.UUID) -> list[asyncpg.Record]:
    return sql("SELECT * FROM price_observation WHERE user_id = $1", uid)


def test_la_vista_espone_esattamente_le_colonne_previste(migrated: Config, sql: Sql) -> None:
    righe = sql(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name = 'price_observation'"
        " ORDER BY ordinal_position"
    )
    assert [r["column_name"] for r in righe] == COLONNE


def test_latte_a_pezzo_6x1L_a_5_34_vale_0_89_al_litro(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid, dimensione_base="6")  # confezione 6 x 1 L = 6 L
    _riga_scontrino(sql, uid, pid, "1", "5.34")
    [riga] = _osservazioni(sql, uid)
    assert round(riga["prezzo_unitario"], 2) == Decimal("0.89")
    assert (riga["fonte"], riga["promo"], riga["catena"]) == ("scontrino", False, "lidl")
    assert (riga["group_id"], riga["product_id"]) == (gid, pid)
    assert riga["data"] == date(2026, 11, 10)


def test_banane_a_peso_variabile_1_234_kg_a_2_09_valgono_1_69_al_kg(
    migrated: Config, sql: Sql
) -> None:
    uid, gid = _utente_e_gruppo(sql, "kg")
    pid = _prodotto(sql, uid, gid, vendita="peso_variabile", dimensione_base=None, unita_base="kg")
    _riga_scontrino(sql, uid, pid, "1.234", "2.09")
    [riga] = _osservazioni(sql, uid)
    assert round(riga["prezzo_unitario"], 2) == Decimal("1.69")


def test_lo_sconto_della_riga_scende_dal_prezzo_e_marca_promo(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid, dimensione_base="6")
    _riga_scontrino(sql, uid, pid, "1", "5.34", sconto="0.60")
    [riga] = _osservazioni(sql, uid)
    assert round(riga["prezzo_unitario"], 2) == Decimal("0.79")
    assert riga["promo"] is True


def test_riga_rifiutata_non_compare(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid, dimensione_base="6")
    _riga_scontrino(sql, uid, pid, "1", "5.34", stato="rifiutato")
    _offerta(sql, uid, gid, "settimanale", stato="rifiutato")
    assert _osservazioni(sql, uid) == []


def test_prodotto_senza_gruppo_o_rifiutato_non_compare(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    senza_gruppo = _prodotto(sql, uid, None, dimensione_base="6")
    rifiutato = _prodotto(sql, uid, gid, dimensione_base="6", stato="rifiutato")
    for minuto, pid in enumerate((senza_gruppo, rifiutato)):
        _riga_scontrino(sql, uid, pid, "1", "5.34", minuto=minuto)
    assert _osservazioni(sql, uid) == []


def test_prodotto_a_pezzo_senza_dimensione_in_un_gruppo_al_litro_non_compare(
    migrated: Config, sql: Sql
) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid, dimensione_base=None)
    _riga_scontrino(sql, uid, pid, "1", "5.34")
    assert _osservazioni(sql, uid) == []


def test_pezzo_senza_dimensione_in_un_gruppo_a_pezzo_vale_un_articolo_venduto(
    migrated: Config, sql: Sql
) -> None:
    # ADR 0024: 3 confezioni di pasta a 3,87 € con 0,30 di sconto riga → 1,19 € a confezione.
    uid, gid = _utente_e_gruppo(sql, "pezzo")
    pid = _prodotto(sql, uid, gid, dimensione_base=None, unita_base="pezzo")
    _riga_scontrino(sql, uid, pid, "3", "3.87", sconto="0.30")
    [riga] = _osservazioni(sql, uid)
    assert riga["prezzo_unitario"] == Decimal("1.1900")
    assert (riga["fonte"], riga["promo"], riga["group_id"]) == ("scontrino", True, gid)


def test_pezzo_con_dimensione_in_un_gruppo_a_pezzo_vale_il_singolo_pezzo(
    migrated: Config, sql: Sql
) -> None:
    # Invariato da 0004: uova da 6 a 2,40 € → 0,40 € a uovo.
    uid, gid = _utente_e_gruppo(sql, "pezzo")
    pid = _prodotto(sql, uid, gid, dimensione_base="6", unita_base="pezzo")
    _riga_scontrino(sql, uid, pid, "1", "2.40")
    [riga] = _osservazioni(sql, uid)
    assert riga["prezzo_unitario"] == Decimal("0.4000")


def test_kg_senza_dimensione_in_un_gruppo_a_pezzo_non_compare(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "pezzo")
    pid = _prodotto(sql, uid, gid, dimensione_base=None, unita_base="kg")
    _riga_scontrino(sql, uid, pid, "1", "2.00")
    assert _osservazioni(sql, uid) == []


def test_pezzo_senza_dimensione_ma_stimato_resta_fuori(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "pezzo")
    pid = _prodotto(sql, uid, gid, dimensione_base=None, unita_base="pezzo")
    sql("UPDATE product SET dimensione_stimata = true WHERE id = $1", pid)
    _riga_scontrino(sql, uid, pid, "1", "1.00")
    assert _osservazioni(sql, uid) == []


def test_downgrade_a_0004_toglie_il_prezzo_a_pezzo_senza_dimensione(
    migrated: Config, sql: Sql
) -> None:
    uid, gid = _utente_e_gruppo(sql, "pezzo")
    pid = _prodotto(sql, uid, gid, dimensione_base=None, unita_base="pezzo")
    _riga_scontrino(sql, uid, pid, "1", "1.00")
    assert len(_osservazioni(sql, uid)) == 1
    command.downgrade(migrated, "0004")
    assert _osservazioni(sql, uid) == []
    command.upgrade(migrated, "head")
    assert len(_osservazioni(sql, uid)) == 1


def test_riga_di_un_prodotto_a_dimensione_stimata_entra_solo_dopo_la_conferma(
    migrated: Config, sql: Sql
) -> None:
    # Un formato proposto dal modello non fa il prezzo di riferimento finché non è rivisto
    # (ADR 0021, punto 2); il ramo dei volantini non cambia.
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid, dimensione_base="6")
    sql("UPDATE product SET dimensione_stimata = true WHERE id = $1", pid)
    _riga_scontrino(sql, uid, pid, "1", "5.34")
    _offerta(sql, uid, gid, "settimanale")
    assert [r["fonte"] for r in _osservazioni(sql, uid)] == ["volantino"]

    sql("UPDATE product SET dimensione_stimata = false WHERE id = $1", pid)
    fonti = sorted(r["fonte"] for r in _osservazioni(sql, uid))
    assert fonti == ["scontrino", "volantino"]


def test_la_vista_resta_security_invoker(migrated: Config, sql: Sql) -> None:
    [riga] = sql("SELECT reloptions FROM pg_class WHERE relname = 'price_observation'")
    assert "security_invoker=true" in riga["reloptions"]


def test_downgrade_a_0002_riporta_le_righe_a_dimensione_stimata_nella_vista(
    migrated: Config, sql: Sql
) -> None:
    command.downgrade(migrated, "0002")
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid, dimensione_base="6")
    _riga_scontrino(sql, uid, pid, "1", "5.34")
    assert [r["fonte"] for r in _osservazioni(sql, uid)] == ["scontrino"]
    [riga] = sql("SELECT reloptions FROM pg_class WHERE relname = 'price_observation'")
    assert "security_invoker=true" in riga["reloptions"]


def test_offerta_di_un_volantino_catalogo_ha_promo_falso(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    _offerta(sql, uid, gid, "catalogo")
    [riga] = _osservazioni(sql, uid)
    assert riga["promo"] is False
    assert (riga["fonte"], riga["catena"]) == ("volantino", "eurospin")
    assert riga["data"] == date(2026, 11, 16)
    assert riga["prezzo_unitario"] == Decimal("1.25")


def test_offerta_di_un_volantino_settimanale_ha_promo_vero(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    _offerta(sql, uid, gid, "settimanale")
    [riga] = _osservazioni(sql, uid)
    assert riga["promo"] is True


def test_offerta_abbinata_al_gruppo_senza_prodotto_compare_col_gruppo(
    migrated: Config, sql: Sql
) -> None:
    # ADR 0023: un volantino non crea catalogo, il gruppo basta.
    uid, gid = _utente_e_gruppo(sql, "L")
    _offerta(sql, uid, gid, "settimanale")
    [riga] = _osservazioni(sql, uid)
    assert (riga["group_id"], riga["product_id"], riga["fonte"]) == (gid, None, "volantino")


def test_offerta_con_prodotto_prende_il_gruppo_dall_offerta(migrated: Config, sql: Sql) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    _, altro = _utente_e_gruppo_dello_stesso(sql, uid)
    pid = _prodotto(sql, uid, altro)
    _offerta(sql, uid, gid, "settimanale", pid=pid)
    [riga] = _osservazioni(sql, uid)
    assert (riga["group_id"], riga["product_id"]) == (gid, pid)


def test_offerta_senza_gruppo_rifiutata_o_senza_prezzo_unitario_non_compare(
    migrated: Config, sql: Sql
) -> None:
    uid, gid = _utente_e_gruppo(sql, "L")
    _offerta(sql, uid, None, "settimanale")
    _offerta(sql, uid, gid, "settimanale", stato="rifiutato")
    _offerta(sql, uid, gid, "settimanale", prezzo_unitario=None)
    assert _osservazioni(sql, uid) == []


def _utente_e_gruppo_dello_stesso(sql: Sql, uid: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    gid = uuid.uuid4()
    sql(
        "INSERT INTO product_group (id, user_id, nome, unita_base, tipo_durata)"
        " VALUES ($1, $2, 'altro', 'L', 'non_deperibile')",
        gid,
        uid,
    )
    return uid, gid


def test_downgrade_a_0003_riporta_il_ramo_dei_volantini_al_prodotto(
    migrated: Config, sql: Sql
) -> None:
    command.downgrade(migrated, "0003")
    uid, gid = _utente_e_gruppo(sql, "L")
    pid = _prodotto(sql, uid, gid)
    fid = uuid.uuid4()
    sql(
        "INSERT INTO flyer (id, user_id, catena, validita_da, validita_a, tipo, sha256)"
        " VALUES ($1, $2, 'lidl', '2026-11-16', '2026-11-22', 'settimanale', 'x')",
        fid,
        uid,
    )
    sql(
        "INSERT INTO offer (id, user_id, flyer_id, testo_grezzo, product_id, prezzo_unitario,"
        " fonte) VALUES ($1, $2, $3, 'o', $4, 1.5, 'volantino')",
        uuid.uuid4(),
        uid,
        fid,
        pid,
    )
    [riga] = _osservazioni(sql, uid)
    assert riga["group_id"] == gid
    command.upgrade(migrated, "head")


def test_downgrade_rimuove_la_vista(migrated: Config, sql: Sql) -> None:
    command.downgrade(migrated, "base")
    assert sql("SELECT 1 FROM pg_views WHERE viewname = 'price_observation'") == []


def test_alembic_check_non_vede_la_vista_come_differenza(migrated: Config) -> None:
    command.check(migrated)
