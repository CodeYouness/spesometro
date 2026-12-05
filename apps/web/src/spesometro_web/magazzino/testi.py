"""Testi e ordini della pagina `/magazzino`: funzioni pure, testate senza NiceGUI.

Le regole sono quelle di `spesometro_core.magazzino` (stato, residuo, quantità in lista,
arrotondamenti); qui solo come si mostrano. I numeri sono all'italiana, con la virgola.
"""

import uuid
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from spesometro_core import UnitaBase
from spesometro_core.magazzino import (
    Scorta,
    StatoScorta,
    arrotonda_quantita,
    scorta,
)
from spesometro_db.magazzino import VoceMagazzino

from spesometro_web.salvataggio.vista_bozza import numero

TESTO_STIMA_PROVVISORIA = "stima provvisoria"
TESTO_MAGAZZINO_VUOTO = "Nessun prodotto in magazzino: carica uno scontrino"
TESTO_MAGAZZINO_NON_DISPONIBILE = "Il magazzino non si può leggere ora: riprova tra poco."


def _numero(valore: Decimal) -> str:
    """Con la virgola e senza decimali inutili: 2.0 → 2; 1.50 → 1,5."""
    if valore == valore.to_integral_value():
        return numero(valore.quantize(Decimal(1)))
    return numero(valore.normalize())


def _unita(quantita: Decimal, unita_base: UnitaBase) -> str:
    if unita_base is UnitaBase.PEZZO:
        return "pezzo" if quantita == 1 else "pezzi"
    return unita_base.value


def testo_quantita(quantita: Decimal, unita_base: UnitaBase) -> str:
    """La quantità stimata, arrotondata con `arrotonda_quantita` e con «≈»: «≈ 2 L», «≈ 1,5 kg»,
    «≈ 3 pezzi». Una quantità positiva non si mostra mai come «≈ 0»."""
    arrotondata = arrotonda_quantita(quantita, unita_base)
    return f"≈ {_numero(arrotondata)} {_unita(arrotondata, unita_base)}"


_TESTI_STATO = {
    StatoScorta.IN_CASA: "in casa",
    StatoScorta.PROBABILMENTE_FINITO: "probabilmente finito",
    StatoScorta.NON_STIMABILE: "consumo non ancora stimabile",
}


def testo_stato(stato: StatoScorta) -> str:
    return _TESTI_STATO[stato]


def testo_ultimo_acquisto(giorno: date) -> str:
    return f"ultimo acquisto: {giorno:%d/%m/%Y}"


# Prima ciò che è finito, poi ciò che è in casa, in fondo ciò che non si stima.
_POSTO_DELLO_STATO = {
    StatoScorta.PROBABILMENTE_FINITO: 0,
    StatoScorta.IN_CASA: 1,
    StatoScorta.NON_STIMABILE: 2,
}


def voci_in_ordine(
    voci: Iterable[VoceMagazzino], *, oggi: date
) -> list[tuple[VoceMagazzino, Scorta]]:
    """Le voci con la loro scorta di `oggi`, nell'ordine della pagina: prima «probabilmente
    finito», poi «in casa» per data di fine stimata, in fondo «consumo non ancora stimabile»; a
    parità per nome del gruppo (decisione 9 del 3/12), poi per id."""
    con_scorta = [(voce, scorta(voce.stima, voce.tipo_durata, oggi=oggi)) for voce in voci]

    def chiave(coppia: tuple[VoceMagazzino, Scorta]) -> tuple[int, date, str, uuid.UUID]:
        voce, adesso = coppia
        fine = adesso.fine_stimata if adesso.stato is StatoScorta.IN_CASA else None
        return (
            _POSTO_DELLO_STATO[adesso.stato],
            fine or date.min,
            voce.nome_gruppo.casefold(),
            voce.group_id,
        )

    return sorted(con_scorta, key=chiave)
