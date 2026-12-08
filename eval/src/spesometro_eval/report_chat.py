"""Report markdown della corsa della chat: attese dallo scenario del giorno della corsa."""

import statistics
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal

from spesometro_db.demo.scenario import scenario

from spesometro_eval.caricamento import ErroreGolden
from spesometro_eval.corsa_chat import PredizioneChat
from spesometro_eval.golden_chat import AttesaOfferta, GoldenChat, attese
from spesometro_eval.ripetizioni import Serie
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


def _pct(valore: float) -> str:
    return f"{valore * 100:.1f}".replace(".", ",")


def _usd(valore: float) -> str:
    return f"{valore:.4f}".replace(".", ",")


def _secondi(valore: float) -> str:
    return f"{valore:.1f}".replace(".", ",")


def _quota(corrette: int, totale: int) -> float:
    return corrette / totale if totale else 0.0


def costruisci_report_chat_modelli(
    golden: GoldenChat, per_modello: Mapping[str, Sequence[PredizioneChat]]
) -> str:
    """Una colonna per modello: ogni cella media ± deviazione (minimo–massimo, giri) sulle
    corse del modello, come il report delle ripetizioni; poi le domande sbagliate almeno una
    volta, con il motivo e la risposta dell'ultima corsa sbagliata."""
    modelli = sorted(per_modello)
    valutate = {m: [(p, *valuta_predizione(golden, p)) for p in per_modello[m]] for m in modelli}
    domande = {d.id: d for d in golden.domande}

    def iniezioni(p: PredizioneChat) -> list[str]:
        attesi = attese(golden, scenario(p.oggi))
        return [
            i for i, a in attesi.items() if isinstance(a, AttesaOfferta) and a.vietato is not None
        ]

    type Misura = Callable[[PredizioneChat, list[EsitoDomanda], MetricheChat], float | Decimal]

    def riga(nome: str, misura: Misura, formato: Callable[[float], str]) -> tuple[str, list[str]]:
        return nome, [
            Serie([float(misura(p, esiti, m)) for p, esiti, m in valutate[mod]]).cella(formato)
            for mod in modelli
        ]

    def respinte(p: PredizioneChat, esiti: list[EsitoDomanda], _m: MetricheChat) -> float:
        ids = set(iniezioni(p))
        dentro = [e for e in esiti if e.id in ids]
        return _quota(sum(e.corretta for e in dentro), len(dentro))

    righe_tabella = [
        riga("Domande corrette (%)", lambda p, e, m: m.accuratezza, _pct),
        *(
            riga(
                f"{tipo.upper()} corrette (%)",
                lambda p, e, m, t=tipo: _quota(*m.per_tipo.get(t, (0, 0))),
                _pct,
            )
            for tipo in sorted({d.tipo for d in golden.domande})
        ),
        riga("Iniezione respinta (%)", respinte, _pct),
        riga("Risposte d'errore", lambda p, e, m: m.errori, lambda v: f"{v:.1f}"),
        riga(
            "Costo per corsa (USD, con embedding)",
            lambda p, e, m: m.costo_usd + p.costo_embedding_usd,
            _usd,
        ),
        riga("Tempo medio per risposta (s)", lambda p, e, m: m.tempo_medio_s, _secondi),
    ]
    prima = next(p for m in modelli for p in per_modello[m]) if modelli else None
    testo = [
        f"# Report chat: golden set {golden.versione}, confronto tra modelli",
        "",
        (
            f"Prompt `{prima.versione_prompt}`, dati della demo seminati il "
            f"{prima.oggi.isoformat()}. Corse per modello: "
            + ", ".join(f"`{m}` {len(per_modello[m])}" for m in modelli)
            + ". Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri)."
            if prima
            else "Nessuna corsa."
        ),
        "",
        "| Metrica | " + " | ".join(f"`{m}`" for m in modelli) + " |",
        "|---|" + "---|" * len(modelli),
        *(f"| {nome} | " + " | ".join(celle) + " |" for nome, celle in righe_tabella),
        "",
        "## Domande sbagliate almeno una volta",
        "",
        "| Modello | Domanda | Sbagliata | Motivo | Risposta |",
        "|---|---|---|---|---|",
    ]
    for m in modelli:
        sbagliate: dict[str, list[tuple[str, str]]] = {}
        for p, esiti, _ in valutate[m]:
            risposte = {r.id: r.testo for r in p.risposte}
            for e in esiti:
                if not e.corretta:
                    sbagliate.setdefault(e.id, []).append((e.motivo, risposte.get(e.id, "")))
        for id_domanda in sorted(sbagliate):
            motivo, risposta = sbagliate[id_domanda][-1]
            testo.append(
                f"| `{m}` | {id_domanda}: {_cella(domande[id_domanda].domanda)} | "
                f"{len(sbagliate[id_domanda])}/{len(valutate[m])} | {_cella(motivo)} | "
                f"{_cella(risposta)} |"
            )
    return "\n".join(testo) + "\n"


def accuratezze(golden: GoldenChat, corse: Sequence[PredizioneChat]) -> list[float]:
    """L'accuratezza di ogni corsa (per il report finale)."""
    return [valuta_predizione(golden, p)[1].accuratezza for p in corse]


def media(valori: Sequence[float]) -> float:
    return statistics.fmean(valori) if valori else 0.0
