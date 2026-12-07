"""chat: pgvector, embedding delle offerte, conversazioni e messaggi (ADR 0031)

Estensione `vector` nello schema `extensions`, come `pg_trgm` (advisor Supabase, lint 0014):
il downgrade non la toglie. `offer.embedding` è un `vector(1024)` di `mistral-embed-2312`,
nullable finché non è calcolato; nessun indice, scansione esatta (ADR 0010).
`chat_conversation`: al più una aperta per utente (indice unico parziale su `archiviata_il IS
NULL`). `chat_message`: chiave esterna composta verso la conversazione (stesso utente, ADR 0014
punto 17) con cascade, indice per utente e `creato_il` (spesa e quota del giorno). RLS senza
policy sulle tabelle nuove (ADR 0014 punto 5).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VECTOR_IN_EXTENSIONS = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
        WHERE e.extname = 'vector' AND n.nspname <> 'extensions'
    ) THEN
        ALTER EXTENSION vector SET SCHEMA extensions;
    END IF;
END $$
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS extensions")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions")
    op.execute(VECTOR_IN_EXTENSIONS)
    # Tipo qualificato con lo schema: si trova anche senza `extensions` nel `search_path`.
    op.execute("ALTER TABLE offer ADD COLUMN embedding extensions.vector(1024)")

    op.create_table(
        "chat_conversation",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "creata_il",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("archiviata_il", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_chat_conversation_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_conversation")),
        sa.UniqueConstraint("user_id", "id", name=op.f("uq_chat_conversation_user_id_id")),
    )
    op.create_index(
        "uq_chat_conversation_user_id_aperta",
        "chat_conversation",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("archiviata_il IS NULL"),
    )
    op.execute("ALTER TABLE chat_conversation ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "chat_message",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("ruolo", sa.Text(), nullable=False),
        sa.Column("testo", sa.Text(), nullable=False),
        sa.Column("fonti", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("errore", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("token_ingresso", sa.Integer(), nullable=True),
        sa.Column("token_uscita", sa.Integer(), nullable=True),
        sa.Column("costo_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("modello", sa.Text(), nullable=True),
        sa.Column(
            "creato_il",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("ruolo IN ('utente', 'assistente')", name=op.f("ck_chat_message_ruolo")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["chat_conversation.id", "chat_conversation.user_id"],
            name=op.f("fk_chat_message_conversation_id_chat_conversation"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_chat_message_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_message")),
    )
    op.create_index("ix_chat_message_user_id_creato_il", "chat_message", ["user_id", "creato_il"])
    op.execute("ALTER TABLE chat_message ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_chat_message_user_id_creato_il", table_name="chat_message")
    op.drop_table("chat_message")
    op.drop_index("uq_chat_conversation_user_id_aperta", table_name="chat_conversation")
    op.drop_table("chat_conversation")
    op.drop_column("offer", "embedding")
    # `vector` resta, come `pg_trgm`: su Supabase sta nello schema `extensions`.
