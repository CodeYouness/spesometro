"""Le righe comprate per l'indice dei prezzi personale (ADR 0043).

Si leggono le righe di scontrino e non la vista `price_observation`: la vista scarta i prodotti
col formato stimato o senza formato, che qui vanno bene perché ogni prodotto si confronta con sé
stesso. Le righe senza un prodotto utilizzabile restano, senza `prodotto`: contano nella
copertura.
"""

import uuid
from datetime import date

from spesometro_core import Catena, StatoProvenienza, UnitaDiVendita
from spesometro_core.indice_prezzi import (
    AndamentoPrezzi,
    ProdottoComprato,
    RigaComprata,
    StoricoCorto,
    andamento_prezzi,
)
from sqlalchemy import select

from spesometro_db.coda import FabbricaSessioni
from spesometro_db.models import Product, ProductGroup, Receipt, ReceiptLine

_RIFIUTATO = StatoProvenienza.RIFIUTATO.value


async def andamento_dell_utente(
    session_factory: FabbricaSessioni, *, user_id: uuid.UUID, oggi: date
) -> AndamentoPrezzi | StoricoCorto | None:
    """L'andamento dei prezzi dell'utente a `oggi` (`andamento_prezzi`)."""
    async with session_factory() as session:
        righe = await session.execute(
            select(
                Receipt.data_ora,
                Receipt.catena,
                ReceiptLine.quantita,
                ReceiptLine.prezzo,
                ReceiptLine.sconto,
                ReceiptLine.stato,
                Product.id.label("product_id"),
                Product.nome.label("nome_prodotto"),
                Product.stato.label("stato_prodotto"),
                Product.unita_di_vendita,
                ProductGroup.id.label("group_id"),
                ProductGroup.nome.label("nome_gruppo"),
                ProductGroup.categoria,
            )
            .select_from(ReceiptLine)
            .join(
                Receipt,
                (Receipt.user_id == ReceiptLine.user_id) & (Receipt.id == ReceiptLine.receipt_id),
            )
            .outerjoin(
                Product,
                (Product.user_id == ReceiptLine.user_id)
                & (Product.id == ReceiptLine.product_id)
                & (Product.stato != _RIFIUTATO),
            )
            .outerjoin(
                ProductGroup,
                (ProductGroup.user_id == Product.user_id) & (ProductGroup.id == Product.group_id),
            )
            .where(ReceiptLine.user_id == user_id, ReceiptLine.non_prodotto.is_(False))
        )
        comprate = [
            RigaComprata(
                giorno=r.data_ora.date(),
                catena=Catena(r.catena),
                quantita=r.quantita,
                prezzo=r.prezzo,
                sconto=r.sconto,
                prodotto=None
                if r.group_id is None or r.stato == _RIFIUTATO
                else ProdottoComprato(
                    product_id=r.product_id,
                    nome=r.nome_prodotto,
                    a_peso=r.unita_di_vendita == UnitaDiVendita.PESO_VARIABILE,
                    non_rivisto=r.stato_prodotto == StatoProvenienza.AUTO,
                    group_id=r.group_id,
                    nome_gruppo=r.nome_gruppo,
                    categoria=r.categoria,
                ),
            )
            for r in righe
        ]
    return andamento_prezzi(comprate, oggi=oggi)
