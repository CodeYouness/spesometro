"""Dati della lista ottimizzata in forma JSON (stringhe, numeri come testo, liste, dizionari).

Lo stato del grafo si salva nel checkpoint e la lista approvata in `shopping_list.righe`: niente
oggetti Python nello stato, così il checkpoint non dipende dalla deserializzazione di classi.
Decimali come stringhe, UUID come stringhe, enumerazioni col loro valore.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from spesometro_core import (
    Attributo,
    Catena,
    CondizioneOfferta,
    LivelloConfidenza,
    StatoProvenienza,
    TipoDurata,
    TipoEsclusione,
    UnitaBase,
)
from spesometro_core.lista import (
    Esclusione,
    GruppoPerLista,
    OffertaPerLista,
    Proposta,
    Riga,
)
from spesometro_core.verdetto import Misura, OffertaDaGiudicare
from spesometro_db.lista import Preferenze

type Json = dict[str, Any]


def _d(valore: Decimal | None) -> str | None:
    return None if valore is None else str(valore)


def _D(valore: str | None) -> Decimal | None:
    return None if valore is None else Decimal(valore)


def offerta_a_json(o: OffertaPerLista) -> Json:
    g = o.offerta
    return {
        "chiave": str(o.chiave),
        "catena": g.catena.value,
        "prezzo_unitario": _d(g.prezzo_unitario),
        "unita": None if g.unita is None else g.unita.value,
        "prezzo_confezione": _d(g.prezzo_confezione),
        "condizione": g.condizione.value,
        "stato": g.stato.value,
        "quantita_minima": o.quantita_minima,
        "limite_pezzi": o.limite_pezzi,
        "confezione_in_unita_base": _d(o.confezione_in_unita_base),
        "attributi": sorted(a.value for a in o.attributi),
        "attributi_verificati": o.attributi_verificati,
    }


def offerta_da_json(j: Json) -> OffertaPerLista:
    return OffertaPerLista(
        chiave=j["chiave"],
        offerta=OffertaDaGiudicare(
            catena=Catena(j["catena"]),
            prezzo_unitario=_D(j["prezzo_unitario"]),
            unita=None if j["unita"] is None else UnitaBase(j["unita"]),
            prezzo_confezione=_D(j["prezzo_confezione"]),
            condizione=CondizioneOfferta(j["condizione"]),
            stato=StatoProvenienza(j["stato"]),
        ),
        quantita_minima=j["quantita_minima"],
        limite_pezzi=j["limite_pezzi"],
        confezione_in_unita_base=_D(j["confezione_in_unita_base"]),
        attributi=frozenset(Attributo(a) for a in j["attributi"]),
        attributi_verificati=j["attributi_verificati"],
    )


def gruppo_a_json(g: GruppoPerLista) -> Json:
    return {
        "group_id": str(g.group_id),
        "nome": g.nome,
        "unita_base": g.unita_base.value,
        "quantita": str(g.quantita),
        "offerte": {
            c.value: [offerta_a_json(o) for o in offerte] for c, offerte in g.offerte.items()
        },
        "ultimi_pagati": {
            c.value: {m.value: str(p) for m, p in per_misura.items()}
            for c, per_misura in g.ultimi_pagati.items()
        },
        "riferimenti": {m.value: _d(r) for m, r in g.riferimenti.items()},
        "tipo_durata": g.tipo_durata.value,
        "tasso_consumo": _d(g.tasso_consumo),
        "livello_confidenza": g.livello_confidenza.value,
        "residuo": _d(g.residuo),
        "durata_tipica_giorni": g.durata_tipica_giorni,
        "giorni_alla_scadenza": g.giorni_alla_scadenza,
    }


def gruppo_da_json(j: Json) -> GruppoPerLista:
    return GruppoPerLista(
        group_id=uuid.UUID(j["group_id"]),
        nome=j["nome"],
        unita_base=UnitaBase(j["unita_base"]),
        quantita=Decimal(j["quantita"]),
        offerte={
            Catena(c): tuple(offerta_da_json(o) for o in offerte)
            for c, offerte in j["offerte"].items()
        },
        ultimi_pagati={
            Catena(c): {Misura(m): Decimal(p) for m, p in per_misura.items()}
            for c, per_misura in j["ultimi_pagati"].items()
        },
        riferimenti={Misura(m): _D(r) for m, r in j["riferimenti"].items()},
        tipo_durata=TipoDurata(j["tipo_durata"]),
        tasso_consumo=_D(j["tasso_consumo"]),
        livello_confidenza=LivelloConfidenza(j["livello_confidenza"]),
        residuo=_D(j["residuo"]),
        durata_tipica_giorni=j["durata_tipica_giorni"],
        # Assente nei checkpoint di prima del magazzino completo.
        giorni_alla_scadenza=j.get("giorni_alla_scadenza"),
    )


def preferenze_a_json(p: Preferenze) -> Json:
    return {
        "catena_abituale": None if p.catena_abituale is None else p.catena_abituale.value,
        "carte_fedelta": [c.value for c in p.carte_fedelta],
        "risparmio_minimo_per_negozio": str(p.risparmio_minimo_per_negozio),
        "max_negozi": p.max_negozi,
        "scorta_sconto_minimo": str(p.scorta_sconto_minimo),
        "scorta_budget": str(p.scorta_budget),
        "esclusioni": [[e.attributo.value, e.tipo.value] for e in p.esclusioni],
    }


def preferenze_da_json(j: Json) -> Preferenze:
    return Preferenze(
        catena_abituale=None if j["catena_abituale"] is None else Catena(j["catena_abituale"]),
        carte_fedelta=tuple(Catena(c) for c in j["carte_fedelta"]),
        risparmio_minimo_per_negozio=Decimal(j["risparmio_minimo_per_negozio"]),
        max_negozi=j["max_negozi"],
        scorta_sconto_minimo=Decimal(j["scorta_sconto_minimo"]),
        scorta_budget=Decimal(j["scorta_budget"]),
        esclusioni=tuple(Esclusione(Attributo(a), TipoEsclusione(t)) for a, t in j["esclusioni"]),
    )


def giorni_a_json(giorni: list[tuple[date, Catena]]) -> list[list[str]]:
    return [[g.isoformat(), c.value] for g, c in giorni]


def giorni_da_json(j: list[list[str]]) -> list[tuple[date, Catena]]:
    return [(date.fromisoformat(g), Catena(c)) for g, c in j]


def riga_a_json(r: Riga, segni: Json | None = None) -> Json:
    """Una riga della proposta per la pagina e per `shopping_list.righe`; `segni` aggiunge i
    badge del magazzino («stima provvisoria», «non rivisto») e `prossimo_e_il_secondo` per «Ne ho
    ancora»."""
    prezzo = r.prezzo
    # Una riga di sola scorta extra (anche nella catena dell'offerta, accanto alla riga del
    # gruppo in un'altra catena) ha una chiave propria: nella pagina non si confonde.
    sola_scorta = r.scorta_extra > 0 and r.scorta_extra == r.quantita
    return {
        "chiave": f"{r.group_id}:scorta" if sola_scorta else str(r.group_id),
        "sola_scorta": sola_scorta,
        "group_id": str(r.group_id),
        "nome": r.nome,
        "unita_base": r.unita_base.value,
        "quantita": str(r.quantita),
        "catena": r.catena.value,
        "prezzo": None if prezzo is None else str(prezzo.prezzo),
        "misura": None if prezzo is None else prezzo.misura.value,
        "fonte": None if prezzo is None else prezzo.fonte.value,
        "costo": _d(r.costo),
        "scorta_extra": str(r.scorta_extra),
        "scarti": sorted(s.value for s in r.scarti),
        **(segni or {}),
    }


def proposta_a_json(p: Proposta, segni: dict[str, Json] | None = None) -> Json:
    segni = segni or {}
    return {
        "abituale": p.abituale.catena.value,
        "abituale_dedotta": p.abituale.dedotta,
        "catene": [c.value for c in p.catene],
        "righe": [riga_a_json(r, segni.get(str(r.group_id))) for r in p.righe],
        "risparmi": {c.value: str(r) for c, r in p.risparmi.items()},
        "totale": str(p.totale),
        "risparmio": str(p.risparmio),
        "risparmio_scorta": str(p.risparmio_scorta),
        "spiegazione": list(p.spiegazione),
    }
