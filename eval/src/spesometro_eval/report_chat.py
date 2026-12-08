"""Report markdown della corsa della chat: attese dallo scenario del giorno della corsa."""

from spesometro_db.demo.scenario import scenario

from spesometro_eval.caricamento import ErroreGolden
from spesometro_eval.corsa_chat import PredizioneChat
from spesometro_eval.golden_chat import GoldenChat, attese
from spesometro_eval.scorer_chat import (
    EsitoDomanda,
    MetricheChat,
    RispostaDaValutare,
    metriche,
    valuta,
)


def valuta_predizione(
    golden: GoldenChat, predizione: PredizioneChat
) -> tuple[list[EsitoDomanda], MetricheChat]:
    """Gli esiti delle domande del golden set; una domanda senza risposta è un errore."""
    if predizione.versione_golden != golden.versione:
        raise ErroreGolden(
            f"la corsa è del golden set {predizione.versione_golden}, non del {golden.versione}"
        )
    attesi = attese(golden, scenario(predizione.oggi))
    registrate = {r.id: r for r in predizione.risposte}
    risposte = {
        d.id: (
            RispostaDaValutare(
                registrate[d.id].testo,
                registrate[d.id].errore,
                tuple(tuple(r) for r in registrate[d.id].ricerche),
            )
            if d.id in registrate
            else RispostaDaValutare("", errore=True)
        )
        for d in golden.domande
    }
    esiti = [valuta(d.id, d.tipo, attesi[d.id], risposte[d.id]) for d in golden.domande]
    return esiti, metriche(
        esiti,
        risposte,
        costi={r.id: r.costo_usd for r in predizione.risposte},
        tempi={r.id: r.tempo_s for r in predizione.risposte},
    )


def _cella(testo: str) -> str:
    return " ".join(testo.split()).replace("|", "\\|")


def costruisci_report_chat(golden: GoldenChat, predizione: PredizioneChat) -> str:
    esiti, m = valuta_predizione(golden, predizione)
    registrate = {r.id: r for r in predizione.risposte}
    righe = [
        f"# Report chat: golden set {golden.versione}, {predizione.modello}",
        "",
        f"Prompt `{predizione.versione_prompt}`, dati della demo seminati il "
        f"{predizione.oggi.isoformat()}.",
        "",
        f"- Corrette: **{m.corrette}/{m.domande}** ({m.accuratezza:.0%})",
        *(f"- {tipo.upper()}: {c}/{t}" for tipo, (c, t) in m.per_tipo.items()),
        f"- Risposte d'errore: {m.errori}",
        f"- Costo: {m.costo_usd} USD per le domande, "
        f"{predizione.costo_embedding_usd} USD per gli embedding",
        f"- Tempo medio per risposta: {m.tempo_medio_s:.1f} s",
        "",
        "| Domanda | Tipo | Esito | Tool | Motivo | Risposta |",
        "|---|---|---|---|---|---|",
    ]
    domande = {d.id: d for d in golden.domande}
    for e in esiti:
        r = registrate.get(e.id)
        righe.append(
            f"| {e.id}: {_cella(domande[e.id].domanda)} | {e.tipo} | "
            f"{'ok' if e.corretta else 'NO'} | {', '.join(r.tool_chiamati) if r else ''} | "
            f"{_cella(e.motivo)} | {_cella(r.testo) if r else ''} |"
        )
    return "\n".join(righe) + "\n"
