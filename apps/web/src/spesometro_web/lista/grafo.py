"""Grafo della lista ottimizzata con approvazione umana (SPEC §3.5, ADR 0026).

Un solo grafo LangGraph, deterministico, senza modelli: è un workflow con approvazione umana,
non un agente. Nodi:

    stima_fabbisogno → genera_lista → confronta_offerte → ottimizza_carrello
        → approvazione (interrupt) ─┬─ modifica → genera_lista
                                    ├─ approva  → esporta → fine
                                    └─ scarta   → scarta  → fine

Prima dell'`interrupt()` solo letture (il ricalcolo del magazzino è idempotente e riallinea le
stime: non è un effetto della lista). Scrivono solo `esporta` e `scarta`, sulla riga
`shopping_list` della proposta, il cui id è il `thread_id`. Lo stato è JSON (`serializza`): il
checkpoint su Postgres non deserializza classi.
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, NotRequired, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from spesometro_core.lista import (
    aggiungi_scorta_extra,
    catena_abituale,
    lista_come_testo,
    ottimizza,
)
from spesometro_core.magazzino import arrotonda_quantita, da_comprare, stima_provvisoria
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.lista import chiudi_proposta, esclusa_dalla_lista, leggi_dati_per_la_lista
from spesometro_db.magazzino import VoceMagazzino, voci_magazzino

from spesometro_web.lista import serializza
from spesometro_web.magazzino.testi import testo_promemoria

# Ricalcolo del magazzino dell'utente (`ricalcolo.ricalcola_magazzino_dopo`) il giorno dato:
# True se riuscito.
type Ricalcolo = Callable[[FabbricaSessioni, uuid.UUID, date], Awaitable[bool]]


class Modifiche(TypedDict):
    tolte: list[str]  # group_id tolti
    quantita: dict[str, str]  # group_id → quantità in `unità_base`
    senza_scorta: NotRequired[list[str]]  # group_id con la scorta extra tolta


class StatoLista(TypedDict):
    user_id: str
    oggi: str  # data ISO, passata da chi avvia (orologio dell'app)
    lista_id: str
    modifiche: NotRequired[Modifiche]
    fabbisogno: NotRequired[dict[str, str]]  # group_id → quantità stimata
    lista: NotRequired[dict[str, str]]  # dopo le modifiche
    dati: NotRequired[dict[str, Any]]
    proposta: NotRequired[dict[str, Any]]
    esito: NotRequired[Literal["approvata", "scartata", "non_salvata"]]


def _segni(voci: list[VoceMagazzino]) -> dict[str, dict[str, Any]]:
    return {
        str(v.group_id): {
            "stima_provvisoria": stima_provvisoria(
                v.stima.livello, v.numero_acquisti, v.numero_feedback
            ),
            "non_rivisto": v.non_rivisto,
            # Un «Ne ho ancora» ora sarebbe il secondo di seguito: la pagina chiede se non lo
            # compri più (ADR 0029, punto 5). Assente nei checkpoint di prima: la pagina legge
            # con `.get(..., False)`.
            "prossimo_e_il_secondo": v.prossimo_e_il_secondo,
            # Cosa hai comprato l'ultima volta (user story 6 di magazzino-lista).
            "promemoria": testo_promemoria(v.ultimo_acquisto),
        }
        for v in voci
    }


def _quantita_valida(testo: str) -> Decimal | None:
    try:
        q = Decimal(testo.replace(",", "."))
    except (InvalidOperation, AttributeError):
        return None
    return q if q.is_finite() and q >= 0 else None


def unisci_modifiche(prima: Modifiche | None, risposta: Mapping[str, Any]) -> Modifiche:
    """Le modifiche dell'utente si accumulano: una riga tolta resta tolta; una quantità
    cambiata sostituisce la precedente; quantità non valide si ignorano, 0 vale «togli»; una
    scorta extra tolta resta tolta."""
    tolte = set((prima or {}).get("tolte", []))
    quantita = dict((prima or {}).get("quantita", {}))
    senza_scorta = set((prima or {}).get("senza_scorta", []))
    tolte |= {str(g) for g in risposta.get("tolte", [])}
    senza_scorta |= {str(g) for g in risposta.get("senza_scorta", [])}
    for g, q in dict(risposta.get("quantita", {})).items():
        valore = _quantita_valida(str(q))
        if valore is None:
            continue
        if valore == 0:
            tolte.add(str(g))
        else:
            quantita[str(g)] = str(valore)
    return {
        "tolte": sorted(tolte),
        "quantita": {g: q for g, q in quantita.items() if g not in tolte},
        "senza_scorta": sorted(senza_scorta),
    }


def costruisci_grafo(
    *,
    session_factory: FabbricaSessioni,
    ricalcolo: Ricalcolo,
    checkpointer: BaseCheckpointSaver,
) -> CompiledStateGraph:
    async def _voci(user_id: uuid.UUID) -> list[VoceMagazzino]:
        async with session_factory() as session:
            return await voci_magazzino(session, user_id=user_id)

    async def stima_fabbisogno(stato: StatoLista) -> dict[str, Any]:
        user_id, oggi = uuid.UUID(stato["user_id"]), date.fromisoformat(stato["oggi"])
        await ricalcolo(session_factory, user_id, oggi)
        fabbisogno = {}
        for v in await _voci(user_id):
            if esclusa_dalla_lista(v, oggi=oggi):
                continue  # «non lo compro più», o «Ne ho ancora» da meno di una settimana
            q = da_comprare(v.stima, v.tipo_durata, oggi=oggi)
            if q is not None:
                fabbisogno[str(v.group_id)] = str(arrotonda_quantita(q, v.unita_base))
        return {"fabbisogno": fabbisogno}

    def genera_lista(stato: StatoLista) -> dict[str, Any]:
        modifiche = stato.get("modifiche") or {"tolte": [], "quantita": {}}
        lista = {
            g: modifiche["quantita"].get(g, q)
            for g, q in stato.get("fabbisogno", {}).items()
            if g not in modifiche["tolte"]
        }
        return {"lista": lista}

    async def confronta_offerte(stato: StatoLista) -> dict[str, Any]:
        user_id, oggi = uuid.UUID(stato["user_id"]), date.fromisoformat(stato["oggi"])
        modifiche = stato.get("modifiche") or {"tolte": [], "quantita": {}}
        voci = await _voci(user_id)
        dati = await leggi_dati_per_la_lista(
            session_factory,
            user_id=user_id,
            voci=voci,
            oggi=oggi,
            quantita_cambiate={uuid.UUID(g): Decimal(q) for g, q in modifiche["quantita"].items()},
            tolti=[uuid.UUID(g) for g in modifiche["tolte"]],
        )
        return {
            "dati": {
                "preferenze": serializza.preferenze_a_json(dati.preferenze),
                "giorni": serializza.giorni_a_json(dati.giorni_di_spesa),
                "gruppi": [serializza.gruppo_a_json(g) for g in dati.gruppi],
                "segni": _segni(voci),
            }
        }

    def ottimizza_carrello(stato: StatoLista) -> dict[str, Any]:
        dati = stato.get("dati") or {}
        preferenze = serializza.preferenze_da_json(dati["preferenze"])
        gruppi = [serializza.gruppo_da_json(g) for g in dati["gruppi"]]
        abituale = catena_abituale(
            preferenze.catena_abituale,
            serializza.giorni_da_json(dati["giorni"]),
            oggi=date.fromisoformat(stato["oggi"]),
        )
        if abituale is None or not any(g.quantita > 0 for g in gruppi):
            return {"proposta": {"vuota": True, "righe": [], "catene": [], "spiegazione": []}}
        regole = {
            "carte_fedelta": preferenze.carte_fedelta,
            "esclusioni": preferenze.esclusioni,
        }
        # Una quantità scritta dall'utente è quella finale: niente scorta extra sopra.
        modifiche = stato.get("modifiche") or {}
        senza_scorta = {
            uuid.UUID(g)
            for g in [*modifiche.get("senza_scorta", []), *modifiche.get("quantita", {})]
        }
        proposta = ottimizza(
            gruppi,
            abituale=abituale,
            risparmio_minimo=preferenze.risparmio_minimo_per_negozio,
            max_negozi=preferenze.max_negozi,
            **regole,
        )
        proposta = aggiungi_scorta_extra(
            proposta,
            gruppi,
            sconto_minimo=preferenze.scorta_sconto_minimo,
            budget=preferenze.scorta_budget,
            risparmio_minimo=preferenze.risparmio_minimo_per_negozio,
            senza_scorta=senza_scorta,
            **regole,
        )
        json = serializza.proposta_a_json(proposta, dati.get("segni"))
        json["testo"] = lista_come_testo(proposta)
        json["vuota"] = False
        return {"proposta": json}

    def approvazione(stato: StatoLista) -> Command[Literal["genera_lista", "esporta", "scarta"]]:
        # Si riparte da qui alla ripresa: prima dell'interrupt nessun effetto.
        risposta = interrupt(stato.get("proposta"))
        azione = risposta.get("azione") if isinstance(risposta, Mapping) else None
        if azione == "approva" and not (stato.get("proposta") or {}).get("vuota", True):
            return Command(goto="esporta")
        if azione == "modifica":
            return Command(
                goto="genera_lista",
                update={"modifiche": unisci_modifiche(stato.get("modifiche"), risposta)},
            )
        return Command(goto="scarta")

    async def esporta(stato: StatoLista) -> dict[str, Any]:
        p = stato.get("proposta") or {}
        salvata = await chiudi_proposta(
            session_factory,
            user_id=uuid.UUID(stato["user_id"]),
            lista_id=uuid.UUID(stato["lista_id"]),
            approvata=True,
            righe=p["righe"],
            totale=Decimal(p["totale"]),
            risparmio=Decimal(p["risparmio"]),
            spiegazione=p["spiegazione"],
            testo=p["testo"],
        )
        # Nessuna riga aggiornata: la proposta era già stata sostituita (Prepara in un'altra
        # scheda). Non si dice «approvata».
        return {"esito": "approvata" if salvata else "non_salvata"}

    async def scarta(stato: StatoLista) -> dict[str, Any]:
        await chiudi_proposta(
            session_factory,
            user_id=uuid.UUID(stato["user_id"]),
            lista_id=uuid.UUID(stato["lista_id"]),
            approvata=False,
        )
        return {"esito": "scartata"}

    grafo = StateGraph(StatoLista)
    grafo.add_node("stima_fabbisogno", stima_fabbisogno)
    grafo.add_node("genera_lista", genera_lista)
    grafo.add_node("confronta_offerte", confronta_offerte)
    grafo.add_node("ottimizza_carrello", ottimizza_carrello)
    grafo.add_node("approvazione", approvazione)
    grafo.add_node("esporta", esporta)
    grafo.add_node("scarta", scarta)
    grafo.add_edge(START, "stima_fabbisogno")
    grafo.add_edge("stima_fabbisogno", "genera_lista")
    grafo.add_edge("genera_lista", "confronta_offerte")
    grafo.add_edge("confronta_offerte", "ottimizza_carrello")
    grafo.add_edge("ottimizza_carrello", "approvazione")
    grafo.add_edge("esporta", END)
    grafo.add_edge("scarta", END)
    return grafo.compile(checkpointer=checkpointer)
