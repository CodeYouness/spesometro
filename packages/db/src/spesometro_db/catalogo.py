"""Catalogo dell'utente per il matching: righe da abbinare e scrittura di prodotti, gruppi e alias.

Spec del matching («Dove sta il codice»), ADR 0014 e 0021. Le funzioni `valori_*` sono pure:
dalla decisione del dominio ai valori delle righe di `Product`, `ProductGroup` e
`ProductAlias`. Le altre leggono o scrivono nella sessione ricevuta, dentro la transazione di chi
chiama; ogni query filtra per `user_id` (il catalogo è per utente, ADR 0014 punto 8).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from spesometro_core import Catena, Fonte, StatoProvenienza, UnitaBase
from spesometro_core.matching_modello import GruppoNuovo, ProdottoNuovo
from spesometro_core.normalizzazione import Dimensione
from sqlalchemy import insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as insert_pg
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine

# Precisione della colonna `confidenza` della provenienza (`numeric(4,3)`).
_PRECISIONE_CONFIDENZA = Decimal("0.001")


def _confidenza(valore: Decimal) -> Decimal:
    return valore.quantize(_PRECISIONE_CONFIDENZA)


def valori_prodotto(
    prodotto: ProdottoNuovo,
    *,
    dimensione_letta: Dimensione | None,
    user_id: uuid.UUID,
    receipt_id: uuid.UUID,
    group_id: uuid.UUID,
) -> dict[str, Any]:
    """I valori del `Product` nuovo proposto dal modello per una riga dello scontrino.

    Provenienza: `scontrino`, id del `Receipt`, `auto`, confidenza del modello. Gli attributi non
    sono mai verificati (story 11: le allergie restano fail-closed). `dimensione_letta` è il
    formato stampato sulla riga, se la regex l'ha letto: la dimensione originale è quella, nella
    sua unità (multipack portato al totale); altrimenti la dimensione, se c'è, l'ha proposta il
    modello in `unita_base` ed è stimata.
    """
    if prodotto.dimensione is None:
        quantita_originale, unita_originale = None, None
    elif dimensione_letta is not None and not prodotto.dimensione_stimata:
        quantita_originale = dimensione_letta.pezzi * dimensione_letta.quantita
        unita_originale = dimensione_letta.unita
    else:
        quantita_originale, unita_originale = prodotto.dimensione, prodotto.unita_base.value
    return {
        "user_id": user_id,
        "nome": prodotto.nome,
        "marca": prodotto.marca,
        "group_id": group_id,
        "unita_di_vendita": prodotto.unita_di_vendita.value,
        "dimensione_originale_quantita": quantita_originale,
        "dimensione_originale_unita": unita_originale,
        "dimensione_base": prodotto.dimensione,
        "unita_base": prodotto.unita_base.value,
        "attributi": sorted(a.value for a in prodotto.attributi),
        "attributi_verificati": False,
        "dimensione_stimata": prodotto.dimensione_stimata,
        "fonte": Fonte.SCONTRINO.value,
        "fonte_id": receipt_id,
        "stato": StatoProvenienza.AUTO.value,
        "confidenza": _confidenza(prodotto.confidenza),
    }


def valori_gruppo(
    gruppo: GruppoNuovo,
    *,
    user_id: uuid.UUID,
    unita_base: UnitaBase,
    formato_riferimento: Decimal | None,
) -> dict[str, Any]:
    """I valori del `ProductGroup` nuovo: nome e `tipo_durata` dal modello, categoria dalla lista
    chiusa con la sua durata tipica, `unita_base` e formato di riferimento dal prodotto che lo
    fa nascere. Nessuna provenienza: `product_group` non ne ha (ADR 0014), la copre quella del
    `Product`."""
    return {
        "user_id": user_id,
        "nome": gruppo.nome,
        "categoria": gruppo.categoria.value,
        "unita_base": unita_base.value,
        "formato_riferimento": formato_riferimento,
        "tipo_durata": gruppo.tipo_durata.value,
        "durata_tipica_giorni": gruppo.durata_tipica_giorni,
    }


def valori_alias(
    *,
    user_id: uuid.UUID,
    catena: Catena,
    testo_grezzo: str,
    testo_normalizzato: str,
    product_id: uuid.UUID,
    receipt_id: uuid.UUID,
    confidenza: Decimal,
) -> dict[str, Any]:
    """I valori del `ProductAlias` `auto` di un abbinamento (spec, passo 5)."""
    return {
        "user_id": user_id,
        "catena": catena.value,
        "testo_grezzo": testo_grezzo,
        "testo_normalizzato": testo_normalizzato,
        "product_id": product_id,
        "fonte": Fonte.SCONTRINO.value,
        "fonte_id": receipt_id,
        "stato": StatoProvenienza.AUTO.value,
        "confidenza": _confidenza(confidenza),
    }
