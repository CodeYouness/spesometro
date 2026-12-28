"""sessione_accesso: le sessioni aperte, perché reggano ai deploy (ADR 0042)

Solo una tabella nuova: l'impronta dell'id di sessione (mai l'id), l'utente, l'email da mostrare
e l'istante del login. RLS senza policy (ADR 0014 punto 5).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sessione_accesso",
        sa.Column("impronta", sa.Text(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("login_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_sessione_accesso_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("impronta", name=op.f("pk_sessione_accesso")),
    )
    op.create_index("ix_sessione_accesso_user_id", "sessione_accesso", ["user_id"])
    op.execute("ALTER TABLE sessione_accesso ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_sessione_accesso_user_id", table_name="sessione_accesso")
    op.drop_table("sessione_accesso")
