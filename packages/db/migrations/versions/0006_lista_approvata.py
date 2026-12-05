"""lista ottimizzata: preferenze della scorta, `shopping_list`, checkpoint del grafo (ADR 0026)

`app_user` riceve sconto minimo e budget della scorta extra (SPEC §2.3). `shopping_list` tiene
la proposta aperta del grafo (il suo `id` è il `thread_id` del checkpoint) e, all'approvazione,
righe, totali, spiegazione e testo da copiare. Le tabelle del checkpointer di LangGraph si
creano qui e non con `setup()` a runtime (SPEC §3.5): sono le istruzioni di
`BasePostgresSaver.MIGRATIONS` di `langgraph-checkpoint-postgres==3.2.1`, copiate e congelate,
con gli indici senza `CONCURRENTLY` (una migrazione gira in una transazione; le tabelle sono
nuove e vuote). `checkpoint_migrations` registra le versioni 0–9, così `setup()` non avrebbe
nulla da fare. Un test del pacchetto web confronta questa copia con quella della libreria.
RLS senza policy su tutte le tabelle nuove (ADR 0014 punto 5).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `BasePostgresSaver.MIGRATIONS` di langgraph-checkpoint-postgres 3.2.1, in ordine (0–9).
CHECKPOINT_MIGRATIONS = [
    """CREATE TABLE IF NOT EXISTS checkpoint_migrations (
    v INTEGER PRIMARY KEY
);""",
    """CREATE TABLE IF NOT EXISTS checkpoints (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    parent_checkpoint_id TEXT,
    type TEXT,
    checkpoint JSONB NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);""",
    """CREATE TABLE IF NOT EXISTS checkpoint_blobs (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL,
    version TEXT NOT NULL,
    type TEXT NOT NULL,
    blob BYTEA,
    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
);""",
    """CREATE TABLE IF NOT EXISTS checkpoint_writes (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    channel TEXT NOT NULL,
    type TEXT,
    blob BYTEA NOT NULL,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);""",
    "ALTER TABLE checkpoint_blobs ALTER COLUMN blob DROP not null;",
    "SELECT 1;",
    "CREATE INDEX IF NOT EXISTS checkpoints_thread_id_idx ON checkpoints(thread_id);",
    "CREATE INDEX IF NOT EXISTS checkpoint_blobs_thread_id_idx ON checkpoint_blobs(thread_id);",
    "CREATE INDEX IF NOT EXISTS checkpoint_writes_thread_id_idx ON checkpoint_writes(thread_id);",
    "ALTER TABLE checkpoint_writes ADD COLUMN IF NOT EXISTS task_path TEXT NOT NULL DEFAULT '';",
]
TABELLE_CHECKPOINT = (
    "checkpoint_migrations",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
)


def upgrade() -> None:
    op.add_column(
        "app_user",
        sa.Column(
            "scorta_sconto_minimo",
            sa.Numeric(4, 2),
            server_default=sa.text("0.20"),
            nullable=False,
        ),
    )
    op.add_column(
        "app_user",
        sa.Column("scorta_budget", sa.Numeric(8, 2), server_default=sa.text("15"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_app_user_scorta_sconto_minimo"),
        "app_user",
        "scorta_sconto_minimo > 0 AND scorta_sconto_minimo < 1",
    )
    op.create_check_constraint(op.f("ck_app_user_scorta_budget"), "app_user", "scorta_budget >= 0")
    op.create_table(
        "shopping_list",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("stato", sa.Text(), server_default=sa.text("'proposta'"), nullable=False),
        sa.Column(
            "creata_il",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("approvata_il", sa.DateTime(timezone=True), nullable=True),
        sa.Column("righe", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("totale", sa.Numeric(10, 2), nullable=True),
        sa.Column("risparmio", sa.Numeric(10, 2), nullable=True),
        sa.Column("spiegazione", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("testo", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "stato IN ('proposta', 'approvata', 'scartata')",
            name=op.f("ck_shopping_list_stato"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_shopping_list_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopping_list")),
    )
    op.create_index(
        "ix_shopping_list_user_id_stato_creata_il",
        "shopping_list",
        ["user_id", "stato", "creata_il"],
    )
    op.execute("ALTER TABLE shopping_list ENABLE ROW LEVEL SECURITY")
    for istruzione in CHECKPOINT_MIGRATIONS:
        op.execute(istruzione)
    versioni = ", ".join(f"({v})" for v in range(len(CHECKPOINT_MIGRATIONS)))
    op.execute(f"INSERT INTO checkpoint_migrations (v) VALUES {versioni} ON CONFLICT DO NOTHING")
    for tabella in TABELLE_CHECKPOINT:
        op.execute(f"ALTER TABLE {tabella} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for tabella in reversed(TABELLE_CHECKPOINT):
        op.execute(f"DROP TABLE IF EXISTS {tabella}")
    op.drop_index("ix_shopping_list_user_id_stato_creata_il", table_name="shopping_list")
    op.drop_table("shopping_list")
    op.drop_constraint(op.f("ck_app_user_scorta_budget"), "app_user", type_="check")
    op.drop_constraint(op.f("ck_app_user_scorta_sconto_minimo"), "app_user", type_="check")
    op.drop_column("app_user", "scorta_budget")
    op.drop_column("app_user", "scorta_sconto_minimo")
