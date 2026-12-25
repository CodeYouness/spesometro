"""connettore: client e collegamenti MCP (ADR 0038), consegne del catalogo comune (ADR 0039)

Solo tabelle nuove. `mcp_client`: gli assistenti che si registrano da soli, senza `user_id`
(l'utente non c'è ancora) e senza segreti. `mcp_collegamento`: un assistente collegato a un
utente, con la generazione dei token e il sale del loro MAC; nessun token nel database.
`catalogo_consegna`: quali file del catalogo comune sono già stati consegnati a chi; la chiave
esterna verso `flyer` annulla solo `flyer_id`, così la riga resta. RLS senza policy sulle
tabelle nuove (ADR 0014 punto 5).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _istante(nome: str, *, adesso: bool = False, nullable: bool = False) -> sa.Column:
    return sa.Column(
        nome,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if adesso else None,
        nullable=nullable,
    )


def upgrade() -> None:
    op.create_table(
        "mcp_client",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("nome", sa.Text(), nullable=False),
        sa.Column("redirect_uris", postgresql.ARRAY(sa.Text()), nullable=False),
        _istante("creato_il", adesso=True),
        _istante("usato_il", nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_client")),
    )
    op.execute("ALTER TABLE mcp_client ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "mcp_collegamento",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("risorsa", sa.Text(), nullable=False),
        sa.Column("sale", sa.Text(), nullable=False),
        sa.Column("generazione", sa.Integer(), server_default=sa.text("1"), nullable=False),
        _istante("ruotato_il"),
        _istante("creato_il"),
        _istante("ultimo_uso_il", nullable=True),
        sa.Column("chiamate", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_mcp_collegamento_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["mcp_client.id"],
            name=op.f("fk_mcp_collegamento_client_id_mcp_client"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_collegamento")),
    )
    op.create_index("ix_mcp_collegamento_user_id", "mcp_collegamento", ["user_id"])
    op.execute("ALTER TABLE mcp_collegamento ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "catalogo_consegna",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("flyer_id", sa.UUID(), nullable=True),
        _istante("consegnato_il", adesso=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_catalogo_consegna_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["flyer_id", "user_id"],
            ["flyer.id", "flyer.user_id"],
            name=op.f("fk_catalogo_consegna_flyer_id_flyer"),
            ondelete="SET NULL (flyer_id)",
        ),
        sa.PrimaryKeyConstraint("user_id", "sha256", name=op.f("pk_catalogo_consegna")),
    )
    op.execute("ALTER TABLE catalogo_consegna ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("catalogo_consegna")
    op.drop_index("ix_mcp_collegamento_user_id", table_name="mcp_collegamento")
    op.drop_table("mcp_collegamento")
    op.drop_table("mcp_client")
