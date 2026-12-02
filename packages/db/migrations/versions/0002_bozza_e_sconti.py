"""bozza nel Job e sconti di scontrino sul Receipt (ADR 0020)

`job.risultato` e `job.errore` portano la bozza e il suo esito; `job.creato_il` ordina la coda
e fa partire la scadenza delle bozze (i Job già presenti lo ricevono dal default).
`receipt.sconti_scontrino` è la lista di `descrizione` e `importo`. Nessuna tabella nuova,
quindi nessuna RLS nuova; `StatoJob` resta a quattro valori.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "job", sa.Column("risultato", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("job", sa.Column("errore", sa.Text(), nullable=True))
    op.add_column(
        "job",
        sa.Column(
            "creato_il",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "receipt",
        sa.Column(
            "sconti_scontrino",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("receipt", "sconti_scontrino")
    op.drop_column("job", "creato_il")
    op.drop_column("job", "errore")
    op.drop_column("job", "risultato")
