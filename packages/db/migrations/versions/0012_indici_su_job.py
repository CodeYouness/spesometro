"""Indici su job: il prossimo lavoro, i lease scaduti, i lavori recenti di un utente (S5-17)

Solo indici: nessun dato cambia, il codice di prima e quello di dopo funzionano con e senza.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_job_da_prendere",
        "job",
        ["creato_il", "id"],
        postgresql_where=sa.text("stato = 'pending'"),
    )
    op.create_index(
        "ix_job_in_corso",
        "job",
        ["lease_scade_il"],
        postgresql_where=sa.text("stato = 'running'"),
    )
    op.create_index("ix_job_user_id_creato_il", "job", ["user_id", "creato_il"])


def downgrade() -> None:
    op.drop_index("ix_job_user_id_creato_il", table_name="job")
    op.drop_index("ix_job_in_corso", table_name="job")
    op.drop_index("ix_job_da_prendere", table_name="job")
