"""Categorie dei `ProductGroup`: lista chiusa del dominio (spec del matching, Q8; ADR 0021).

Il modello di testo sceglie la categoria solo da qui; un gruppo nuovo eredita `tipo_durata` e
durata tipica di default della sua categoria. I valori sono i default di partenza della spec: un
gruppo può avere durata propria dalla coda di revisione. Per `scadenza_reale` e `non_deperibile`
nessuna durata.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from spesometro_core.enumerazioni import TipoDurata


class Categoria(StrEnum):
    LATTE_E_PANNA = "latte e panna"
    YOGURT_E_DESSERT = "yogurt e dessert"
    FORMAGGI = "formaggi"
    UOVA = "uova"
    BURRO_E_MARGARINA = "burro e margarina"
    PANE_FRESCO = "pane fresco"
    PRODOTTI_DA_FORNO_CONFEZIONATI = "prodotti da forno confezionati"
    FRUTTA = "frutta"
    VERDURA = "verdura"
    CARNE_FRESCA = "carne fresca"
    PESCE_FRESCO = "pesce fresco"
    SALUMI = "salumi"
    PASTA_RISO_E_CEREALI = "pasta, riso e cereali"
    CONSERVE_E_SUGHI = "conserve e sughi"
    OLIO_ACETO_E_CONDIMENTI = "olio, aceto e condimenti"
    COLAZIONE_DOLCI_E_SNACK = "colazione, dolci e snack"
    SURGELATI = "surgelati"
    ACQUA_E_BIBITE = "acqua e bibite"
    VINO_BIRRA_E_ALCOLICI = "vino, birra e alcolici"
    CAFFE_E_TE = "caffè e tè"
    IGIENE_PERSONALE = "igiene personale"
    PULIZIA_DELLA_CASA = "pulizia della casa"
    CARTA_E_MONOUSO = "carta e monouso"
    ANIMALI = "animali"
    ALTRO = "altro"


@dataclass(frozen=True)
class DurataCategoria:
    tipo_durata: TipoDurata
    durata_tipica_giorni: int | None = None  # solo per `durata_stimata`


def _stimata(giorni: int) -> DurataCategoria:
    return DurataCategoria(TipoDurata.DURATA_STIMATA, giorni)


_REALE = DurataCategoria(TipoDurata.SCADENZA_REALE)
_NON_DEPERIBILE = DurataCategoria(TipoDurata.NON_DEPERIBILE)

CATEGORIE: Mapping[Categoria, DurataCategoria] = {
    Categoria.LATTE_E_PANNA: _stimata(7),
    Categoria.YOGURT_E_DESSERT: _stimata(10),
    Categoria.FORMAGGI: _stimata(14),
    Categoria.UOVA: _stimata(14),
    Categoria.BURRO_E_MARGARINA: _stimata(30),
    Categoria.PANE_FRESCO: _stimata(3),
    Categoria.PRODOTTI_DA_FORNO_CONFEZIONATI: _stimata(21),
    Categoria.FRUTTA: _stimata(7),
    Categoria.VERDURA: _stimata(7),
    Categoria.CARNE_FRESCA: _REALE,
    Categoria.PESCE_FRESCO: _REALE,
    Categoria.SALUMI: _stimata(10),
    Categoria.PASTA_RISO_E_CEREALI: _NON_DEPERIBILE,
    Categoria.CONSERVE_E_SUGHI: _NON_DEPERIBILE,
    Categoria.OLIO_ACETO_E_CONDIMENTI: _NON_DEPERIBILE,
    Categoria.COLAZIONE_DOLCI_E_SNACK: _stimata(30),
    Categoria.SURGELATI: _NON_DEPERIBILE,
    Categoria.ACQUA_E_BIBITE: _NON_DEPERIBILE,
    Categoria.VINO_BIRRA_E_ALCOLICI: _NON_DEPERIBILE,
    Categoria.CAFFE_E_TE: _stimata(30),
    Categoria.IGIENE_PERSONALE: _NON_DEPERIBILE,
    Categoria.PULIZIA_DELLA_CASA: _NON_DEPERIBILE,
    Categoria.CARTA_E_MONOUSO: _NON_DEPERIBILE,
    Categoria.ANIMALI: _stimata(30),
    Categoria.ALTRO: _stimata(30),
}
