"""«non prodotto», dimensione stimata e testo normalizzato degli alias (ADR 0021)

`receipt_line.non_prodotto` marca sacchetti, cauzioni e vuoti riconosciuti per regola: riga
da abbinare = `product_id` vuoto e `non_prodotto` falso. `receipt_line.prodotto_forzato` è vera
quando l'utente ha detto «è un prodotto» di una riga messa da parte: la regola non la mette più
da parte. `product.dimensione_stimata` è vera
quando il formato è proposto dal modello e non letto dalla riga. `product_alias.
testo_normalizzato` è il testo su cui lavorano i trigrammi (la normalizzazione è Python): il
catalogo è vuoto, quindi nessun riempimento. Nessuna tabella nuova, quindi nessuna RLS nuova.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `price_observation` come in 0001, con un segnaposto per il filtro del ramo scontrini. Un
# filtro e non una colonna: la vista è la sorgente unica dei prezzi unitari (ADR 0006) e la
# regola vale per ogni lettore senza che debba ricordarsela. Le colonne non cambiano, quindi
# `CREATE OR REPLACE VIEW` basta; `security_invoker` si ripete perché lo sostituisce.
PRICE_OBSERVATION = """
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
  AND (p.unita_di_vendita = 'peso_variabile' OR p.dimensione_base IS NOT NULL){filtro}
UNION ALL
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

# Il prezzo unitario di una riga si calcola sul formato del Product: se è stimato, la riga
# resta fuori finché una persona non lo conferma. Il ramo dei volantini porta il proprio
# prezzo unitario e non cambia.
SENZA_DIMENSIONE_STIMATA = "\n  AND NOT p.dimensione_stimata"


def upgrade() -> None:
    op.add_column(
        "receipt_line",
        sa.Column("non_prodotto", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "receipt_line",
        sa.Column(
            "prodotto_forzato", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "product",
        sa.Column(
            "dimensione_stimata", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column("product_alias", sa.Column("testo_normalizzato", sa.Text(), nullable=False))
    op.execute(PRICE_OBSERVATION.format(filtro=SENZA_DIMENSIONE_STIMATA))


def downgrade() -> None:
    # Prima la vista di 0001, che non legge `dimensione_stimata`: poi la colonna può cadere.
    op.execute(PRICE_OBSERVATION.format(filtro=""))
    op.drop_column("product_alias", "testo_normalizzato")
    op.drop_column("product", "dimensione_stimata")
    op.drop_column("receipt_line", "prodotto_forzato")
    op.drop_column("receipt_line", "non_prodotto")
