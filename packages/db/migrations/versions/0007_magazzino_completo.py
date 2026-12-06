"""magazzino completo: feedback, «non lo compro più», effetti del feedback sul lotto (ADR 0029)

`inventory_feedback` tiene i «Ne ho ancora» e gli «È finito» dell'utente su un gruppo: sono
consumi osservati che sopravvivono al ricalcolo, che li rilegge con gli acquisti. Chiave esterna
composta verso `product_group` (stesso utente, ADR 0014 punto 17), indice per le letture per
utente, gruppo e giorno. `product_group.non_lo_compro_piu_dal` toglie il gruppo dalla lista
finché un acquisto non è più recente. `inventory_item.finito_il` e `in_casa_fino_al` sono
l'effetto del feedback sul lotto corrente, scritti dal ricalcolo come le altre colonne della
stima. RLS senza policy sulla tabella nuova (ADR 0014 punto 5).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inventory_feedback",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("group_id", sa.UUID(), nullable=False),
        sa.Column("giorno", sa.Date(), nullable=False),
        sa.Column("tipo", sa.Text(), nullable=False),
        sa.Column(
            "creato_il",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "tipo IN ('ne_ho_ancora', 'finito')", name=op.f("ck_inventory_feedback_tipo")
        ),
        sa.ForeignKeyConstraint(
            ["group_id", "user_id"],
            ["product_group.id", "product_group.user_id"],
            name=op.f("fk_inventory_feedback_group_id_product_group"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_inventory_feedback_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_feedback")),
    )
    op.create_index(
        "ix_inventory_feedback_user_id_group_id_giorno",
        "inventory_feedback",
        ["user_id", "group_id", "giorno"],
    )
    op.execute("ALTER TABLE inventory_feedback ENABLE ROW LEVEL SECURITY")
    op.add_column("product_group", sa.Column("non_lo_compro_piu_dal", sa.Date(), nullable=True))
    op.add_column("inventory_item", sa.Column("finito_il", sa.Date(), nullable=True))
    op.add_column("inventory_item", sa.Column("in_casa_fino_al", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("inventory_item", "in_casa_fino_al")
    op.drop_column("inventory_item", "finito_il")
    op.drop_column("product_group", "non_lo_compro_piu_dal")
    op.drop_index("ix_inventory_feedback_user_id_group_id_giorno", table_name="inventory_feedback")
    op.drop_table("inventory_feedback")
