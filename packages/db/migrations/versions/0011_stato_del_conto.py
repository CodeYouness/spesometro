"""app_user: un conto si può bloccare e segnare da eliminare (S5-16)

Due colonne nulle su `app_user`: nessun dato toccato, nessun indice.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("bloccato_il", sa.DateTime(timezone=True)))
    op.add_column("app_user", sa.Column("eliminazione_chiesta_il", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("app_user", "eliminazione_chiesta_il")
    op.drop_column("app_user", "bloccato_il")
