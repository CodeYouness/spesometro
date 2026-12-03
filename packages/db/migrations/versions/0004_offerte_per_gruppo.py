"""offerte abbinate ai gruppi, marca e confezione dell'offerta (ADR 0023)

`offer.group_id` è il gruppo a cui l'offerta è abbinata (un volantino non crea catalogo: il
prodotto resta vuoto salvo l'alias esatto); `offer.gruppo_rifiutato_id` è il gruppo a cui
l'utente ha detto «non è questo», che l'abbinamento non ripropone. `marca` e confezione servono
all'abbinamento e al verdetto. Il ramo dei volantini di `price_observation` legge il gruppo
dall'offerta e non chiede più il prodotto; quello degli scontrini non cambia. Indice per le
letture delle offerte valide. Nessuna tabella nuova, quindi nessuna RLS nuova.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Ramo degli scontrini come in 0003 (con il filtro della dimensione stimata).
RAMO_SCONTRINI = """
CREATE OR REPLACE VIEW price_observation WITH (security_invoker = true) AS
SELECT
    rl.user_id,
    p.group_id,
    rl.product_id,
    r.catena,
    r.data_ora::date AS data,
    ((rl.prezzo - rl.sconto) / (
        CASE p.unita_di_vendita
            WHEN 'peso_variabile' THEN rl.quantita
            ELSE rl.quantita * p.dimensione_base
        END
    ))::numeric(12, 4) AS prezzo_unitario,
    'scontrino'::text AS fonte,
    rl.sconto > 0 AS promo
FROM receipt_line rl
JOIN receipt r ON r.id = rl.receipt_id
JOIN product p ON p.id = rl.product_id
WHERE rl.stato <> 'rifiutato'
  AND p.stato <> 'rifiutato'
  AND p.group_id IS NOT NULL
  AND (p.unita_di_vendita = 'peso_variabile' OR p.dimensione_base IS NOT NULL)
  AND NOT p.dimensione_stimata
UNION ALL
"""

# Le offerte si confrontano per gruppo (ADR 0005, 0023): il gruppo è quello dell'offerta, il
# prodotto c'è solo per un alias esatto e non serve. `catalogo` = listino, non promozione.
RAMO_VOLANTINI_PER_GRUPPO = """
SELECT
    o.user_id,
    o.group_id,
    o.product_id,
    f.catena,
    COALESCE(o.validita_da, f.validita_da) AS data,
    o.prezzo_unitario::numeric(12, 4),
    'volantino'::text AS fonte,
    f.tipo <> 'catalogo' AS promo
FROM offer o
JOIN flyer f ON f.id = o.flyer_id
WHERE o.stato <> 'rifiutato'
  AND o.group_id IS NOT NULL
  AND o.prezzo_unitario IS NOT NULL
"""

# Ramo dei volantini di 0001-0003: per downgrade.
RAMO_VOLANTINI_PER_PRODOTTO = """
SELECT
    o.user_id,
    p.group_id,
    o.product_id,
    f.catena,
    COALESCE(o.validita_da, f.validita_da) AS data,
    o.prezzo_unitario::numeric(12, 4),
    'volantino'::text AS fonte,
    f.tipo <> 'catalogo' AS promo
FROM offer o
JOIN flyer f ON f.id = o.flyer_id
JOIN product p ON p.id = o.product_id
WHERE o.stato <> 'rifiutato'
  AND p.stato <> 'rifiutato'
  AND p.group_id IS NOT NULL
  AND o.prezzo_unitario IS NOT NULL
"""


def upgrade() -> None:
    op.add_column("offer", sa.Column("group_id", sa.UUID(), nullable=True))
    op.add_column("offer", sa.Column("gruppo_rifiutato_id", sa.UUID(), nullable=True))
    op.add_column("offer", sa.Column("marca", sa.Text(), nullable=True))
    op.add_column("offer", sa.Column("confezione_quantita", sa.Numeric(), nullable=True))
    op.add_column("offer", sa.Column("confezione_unita", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_offer_group_id_product_group",
        "offer",
        "product_group",
        ["group_id", "user_id"],
        ["id", "user_id"],
        ondelete="SET NULL (group_id)",
    )
    op.create_foreign_key(
        "fk_offer_gruppo_rifiutato_id_product_group",
        "offer",
        "product_group",
        ["gruppo_rifiutato_id", "user_id"],
        ["id", "user_id"],
        ondelete="SET NULL (gruppo_rifiutato_id)",
    )
    op.create_check_constraint(
        op.f("ck_offer_confezione_unita"), "offer", "confezione_unita IN ('kg', 'L', 'pezzo')"
    )
    op.create_check_constraint(
        op.f("ck_offer_confezione_quantita_positiva"), "offer", "confezione_quantita > 0"
    )
    op.create_index("ix_offer_user_id_validita_a", "offer", ["user_id", "validita_a"])
    op.execute(RAMO_SCONTRINI + RAMO_VOLANTINI_PER_GRUPPO)


def downgrade() -> None:
    # Prima la vista di 0003, che non legge le colonne nuove: poi le colonne possono cadere.
    op.execute(RAMO_SCONTRINI + RAMO_VOLANTINI_PER_PRODOTTO)
    op.drop_index("ix_offer_user_id_validita_a", table_name="offer")
    op.drop_constraint(op.f("ck_offer_confezione_quantita_positiva"), "offer", type_="check")
    op.drop_constraint(op.f("ck_offer_confezione_unita"), "offer", type_="check")
    op.drop_constraint("fk_offer_gruppo_rifiutato_id_product_group", "offer", type_="foreignkey")
    op.drop_constraint("fk_offer_group_id_product_group", "offer", type_="foreignkey")
    op.drop_column("offer", "confezione_unita")
    op.drop_column("offer", "confezione_quantita")
    op.drop_column("offer", "marca")
    op.drop_column("offer", "gruppo_rifiutato_id")
    op.drop_column("offer", "group_id")
