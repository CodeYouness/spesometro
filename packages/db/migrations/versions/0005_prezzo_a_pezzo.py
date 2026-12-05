"""prezzo a pezzo nel ramo degli scontrini di `price_observation` (ADR 0024)

I gruppi nati dagli scontrini sono quasi tutti al `pezzo` e i loro prodotti spesso non hanno
dimensione (la riga non stampa il formato): finora la vista li scartava e quei gruppi non
avevano mai un prezzo di riferimento. Ora un prodotto al pezzo senza dimensione, in un gruppo al
pezzo, dà il prezzo di un articolo venduto: `(prezzo − sconto) / quantità`. Il verdetto lo
confronta a confezione con l'offerta. Restano esclusi i prodotti a dimensione stimata e quelli
senza dimensione in un gruppo in kg o L. Il ramo dei volantini non cambia. Solo la vista: nessuna
tabella nuova, nessuna RLS nuova.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Ramo degli scontrini di 0004 (con 0003): per downgrade.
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

# Ramo dei volantini come in 0004: non cambia.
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

RAMO_SCONTRINI_A_PEZZO = """
CREATE OR REPLACE VIEW price_observation WITH (security_invoker = true) AS
SELECT
    rl.user_id,
    p.group_id,
    rl.product_id,
    r.catena,
    r.data_ora::date AS data,
    ((rl.prezzo - rl.sconto) / (
        CASE
            WHEN p.unita_di_vendita = 'peso_variabile' THEN rl.quantita
            WHEN p.dimensione_base IS NULL THEN rl.quantita
            ELSE rl.quantita * p.dimensione_base
        END
    ))::numeric(12, 4) AS prezzo_unitario,
    'scontrino'::text AS fonte,
    rl.sconto > 0 AS promo
FROM receipt_line rl
JOIN receipt r ON r.id = rl.receipt_id
JOIN product p ON p.id = rl.product_id
JOIN product_group g ON g.id = p.group_id AND g.user_id = p.user_id
WHERE rl.stato <> 'rifiutato'
  AND p.stato <> 'rifiutato'
  AND (
        p.unita_di_vendita = 'peso_variabile'
     OR p.dimensione_base IS NOT NULL
     OR (p.unita_base = 'pezzo' AND g.unita_base = 'pezzo')
  )
  AND NOT p.dimensione_stimata
UNION ALL
"""


def upgrade() -> None:
    op.execute(RAMO_SCONTRINI_A_PEZZO + RAMO_VOLANTINI_PER_GRUPPO)


def downgrade() -> None:
    op.execute(RAMO_SCONTRINI + RAMO_VOLANTINI_PER_GRUPPO)
