"""Report finale unico di `make eval` (SPEC §5, eval-finale 07).

`leggi_corsa` legge una cartella `data/eval-finale/<data>/`; `costi_per_provider` somma la spesa
(serve anche al tetto `TETTO_EVAL`); `costruisci_report_finale` è puro: corsa letta in, markdown
fuori. Ogni sezione riusa il report del suo modulo, con i titoli abbassati di un livello.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from spesometro_eval.caricamento import (
    GoldenMatching,
    GoldenSet,
    Predizioni,
    carica_predizioni,
)
from spesometro_eval.corsa_chat import PredizioneChat, leggi_predizioni_chat
from spesometro_eval.corsa_simulatore import NOME_PREDIZIONE as FILE_SIMULATORE
from spesometro_eval.corsa_simulatore import PredizioneSimulatore, semi_scritti
from spesometro_eval.corsa_simulatore import leggi_predizione as leggi_simulatore
from spesometro_eval.golden_chat import GoldenChat
from spesometro_eval.modelli import PredizioneMatching
from spesometro_eval.report import costruisci_report, percentuale
from spesometro_eval.report_chat import accuratezze, costruisci_report_chat_modelli, media
from spesometro_eval.report_matching import costruisci_report_matching
from spesometro_eval.report_simulatore import (
    LIMITI as LIMITI_SIMULATORE,
)
from spesometro_eval.report_simulatore import (
    sezione_carrello,
    sezione_magazzino,
    sezione_semi,
    sezione_verdetto,
    valuta,
)
from spesometro_eval.rigioco_matching import cartelle_con_rigioco, leggi_predizione
from spesometro_eval.scorer import valuta_scontrini, valuta_volantini
from spesometro_eval.scorer_matching import valuta_matching

CARTELLA_SIMULATORE = "simulatore"

FORECASTING = ("Forecasting", "non fatto: facoltativo (SPEC §5, ADR 0009)")

PREFISSI_CONFRONTI = ("report-ripetizioni-", "report-matching-", "report-chat-")
"""Report già versionati da citare in coda: confronti tra modelli e giri ripetuti."""

LIMITI = [
    "Golden set piccolo: 10 scontrini e 7 pagine di volantino di una sola famiglia; i numeri di "
    "estrazione e matching hanno margini larghi.",
    "Magazzino, verdetto e carrello sono misurati su famiglie simulate (ADR 0033), non su "
    "famiglie vere: valgono per il modello di consumo del simulatore.",
    "La chat è misurata su 23 domande scritte da noi sui dati sintetici della demo.",
    "Forecasting non fatto: facoltativo nella SPEC, nessuna libreria in produzione (ADR 0009).",
]


MINACCE = [
    "**Golden set precompilato da un modello.** Scontrini, pagine di volantino e righe del "
    "matching sono stati precompilati da un modello e verificati a mano: un errore sistematico "
    "del modello sfuggito alla verifica lo favorisce nel confronto, e favorisce chi ragiona "
    "come lui.",
    "**Regola `volantino-v2` vista dopo.** La regola del `testo_grezzo` delle pagine è stata "
    "ricavata dalle annotazioni dopo aver visto le predizioni `volantino-v1` sulle stesse 7 "
    "pagine (ADR 0019): il numero v2 è misurato sui dati usati per scriverla, nessuna pagina "
    "tenuta da parte.",
    "**Prompt `chat-v3` sulle stesse domande.** Prompt e tool della chat sono stati rifiniti "
    "guardando le risposte sulle domande del golden set della chat, poi misurati sulle stesse "
    "domande: senza domande mai viste il numero è ottimista.",
    "**Simulatore senza errori di estrazione.** Le famiglie simulate entrano con righe, "
    "prezzi e abbinamenti giusti (nessun errore di estrazione né di matching): magazzino, "
    "verdetto e carrello misurano le regole dell'app nel caso migliore, non la catena intera.",
    "**Simulatore scritto da noi.** Consumi, prezzi e offerte seguono regole scelte da noi "
    "(ADR 0033): le metriche dicono quanto l'app recupera quelle regole, non quanto vale su "
    "famiglie vere; per questo c'è la baseline «mai finito» accanto all'accuratezza.",
    "**Chat senza RAGAS.** Lo scorer della chat controlla numeri, date, parole attese e "
    "offerte trovate, non fedeltà e pertinenza del testo libero (ADR 0035): una risposta "
    "giusta con una frase inventata accanto passa.",
    "**Una sola famiglia vera.** Scontrini e volantini del golden set vengono da una famiglia "
    "e da tre catene: gli intervalli di confidenza coprono il caso, non la varietà.",
]
"""Minacce alla validità (rifiniture 13): cosa può far sembrare i numeri migliori del vero."""

CONFRONTI_TRA_MODELLI = [
    (
        "Estrazione scontrini: Haiku 5.5 contro Opus 5.5",
        "report-ripetizioni-1-2026-12-05.md",
        "sì",
        "stesso prompt `scontrino-v2`, stessi 10 scontrini, 3 giri completi a testa",
    ),
    (
        "Estrazione scontrini: Haiku 5.5 contro Sonnet 5.5",
        "report-ripetizioni-1-2026-12-05.md",
        "no",
        "Sonnet copia aliquota IVA e prezzo nel `testo_grezzo`: le righe non si allineano e "
        "contano come mancanti (artefatto dello scorer, non errori di lettura)",
    ),
    (
        "Estrazione scontrini: Haiku 5.5 contro Mistral Small 4",
        "report-ripetizioni-1-2026-12-05.md",
        "no",
        "2 giri Mistral su 3 parziali (429 e output non valido): gli scontrini mancanti contano "
        "come estrazione vuota",
    ),
    (
        "Volantini: `volantino-v1` contro `volantino-v2`",
        "report-golden-1-2026-12-02-*.md",
        "no",
        "la regola v2 è ricavata dalle stesse pagine su cui si misura (ADR 0019)",
    ),
    (
        "Matching: Haiku 5.5, Opus 5.5, Sonnet 5.5, Mistral Small 4",
        "report-ripetizioni-1-2026-12-05.md",
        "sì",
        "stesso golden set e prompt `matching-v1`, 6 giri a testa; un giro solo oscilla molto",
    ),
    (
        "Matching: Haiku 5.5 a effort low, high, xhigh",
        "report-ripetizioni-1-2026-12-05-haiku-*.md",
        "sì",
        "stesso modello e prompt, 6 giri per effort",
    ),
    (
        "Matching: Gemini 3.5 Flash-Lite contro Haiku 5.5 xhigh",
        "report-ripetizioni-1-2026-12-06-openrouter.md",
        "sì",
        "6 giri a testa sullo stesso golden set; Gemini via OpenRouter, fuori dalla produzione",
    ),
    (
        "Estrazione: modelli OpenRouter (GPT-6 Luna, MiMo) contro Haiku 5.5",
        "report-ripetizioni-1-2026-12-06-openrouter.md",
        "no",
        "1 solo giro valido su 3 per GPT-6 Luna (schema strict e date non valide), MiMo fermato "
        "a mano dopo 2 giri",
    ),
    (
        "Chat: Haiku 5.5 contro Mistral Small 4",
        "report-finale-2026-12-08.md",
        "sì, con riserva",
        "stesso prompt e stesse domande, 3 giri a testa; il prompt è nato con Mistral come "
        "unico modello, e le domande sono state viste mentre lo si scriveva",
    ),
]
"""Confronti tra modelli già versionati, con il giudizio «equo sì/no» (rifiniture 13)."""


@dataclass
class Corsa:
    """Ciò che `make eval` ha scritto in una cartella, già letto."""

    estrazione: Predizioni = field(default_factory=Predizioni)
    rigiochi: list[PredizioneMatching] = field(default_factory=list)
    chat: dict[str, list[PredizioneChat]] = field(default_factory=dict)
    simulatore: PredizioneSimulatore | None = None
    semi: list[PredizioneSimulatore] = field(default_factory=list)


def leggi_corsa(cartella: Path) -> Corsa:
    """`<modello>/*.json` (estrazione), `<modello>/matching/`, `<modello>/chat/`,
    `simulatore/`; i pezzi mancanti restano vuoti."""
    corsa = Corsa()
    if not cartella.is_dir():
        return corsa
    for modello in sorted(p for p in cartella.iterdir() if p.is_dir()):
        if modello.name != CARTELLA_SIMULATORE and any(modello.glob("*.json")):
            letti = carica_predizioni(modello)
            corsa.estrazione.scontrini += letti.scontrini
            corsa.estrazione.pagine += letti.pagine
    corsa.rigiochi = [leggi_predizione(c) for c in cartelle_con_rigioco(cartella)]
    corsa.chat = leggi_predizioni_chat(cartella)
    file_sim = cartella / CARTELLA_SIMULATORE / FILE_SIMULATORE
    if file_sim.is_file():
        corsa.simulatore = leggi_simulatore(file_sim)
    corsa.semi = [leggi_simulatore(f) for f in semi_scritti(cartella / CARTELLA_SIMULATORE)]
    return corsa


def provider_di(modello: str) -> str:
    if modello.startswith("claude"):
        return "anthropic"
    if modello.startswith(("mistral", "magistral", "pixtral")):
        return "mistral"
    return "altro"


def costi_per_provider(corsa: Corsa) -> dict[str, Decimal]:
    """Spesa reale della corsa per provider; gli embedding della chat sono sempre Mistral."""
    costi: dict[str, Decimal] = defaultdict(Decimal)
    for _, p in [*corsa.estrazione.scontrini, *corsa.estrazione.pagine]:
        costi[provider_di(p.modello)] += p.costo_usd or Decimal(0)
    for r in corsa.rigiochi:
        costi[provider_di(r.modello)] += r.costo_usd or Decimal(0)
    for corse in corsa.chat.values():
        for c in corse:
            costi[provider_di(c.modello)] += sum((r.costo_usd for r in c.risposte), Decimal(0))
            costi["mistral"] += c.costo_embedding_usd
    return dict(sorted(costi.items()))


def _abbassa(titolo: str, testo: str) -> list[str]:
    """Il report di un modulo sotto `## titolo`: via il titolo `#`, ogni altro titolo giù di uno."""
    righe = testo.rstrip("\n").split("\n")
    if righe and righe[0].startswith("# "):
        righe = righe[1:]
    return ["", f"## {titolo}", *[f"#{r}" if r.startswith("#") else r for r in righe]]


def _euro(valore: Decimal) -> str:
    return f"{valore:.2f} €".replace(".", ",")


def _modelli(nomi: Sequence[str]) -> str:
    return ", ".join(f"`{n}`" for n in sorted(set(nomi))) or "—"


def _riepilogo(
    golden: GoldenSet,
    matching: GoldenMatching | None,
    golden_chat: GoldenChat | None,
    corsa: Corsa,
) -> list[tuple[str, str]]:
    """Otto righe, una per modulo della SPEC §5, nell'ordine della tabella."""
    righe: list[tuple[str, str]] = []
    annotati = {a.immagine: a.contenuto for _, a in golden.scontrini}
    predetti = {p.immagine: p.contenuto for _, p in corsa.estrazione.scontrini}
    if predetti:
        m = valuta_scontrini([(a, predetti.get(i)) for i, a in annotati.items()])
        righe.append(
            (
                "Estrazione scontrini",
                f"cifre errate {percentuale(m.cifre_errate)} su {len(annotati)} scontrini "
                f"({_modelli([p.modello for _, p in corsa.estrazione.scontrini])}): sulle "
                f"righe allineate {percentuale(m.cifre_errate_allineate)}, righe annotate non "
                f"allineate {percentuale(m.righe_mancanti)}",
            )
        )
    else:
        righe.append(("Estrazione scontrini", "non misurata in questa corsa"))
    pagine = {p.immagine: p.contenuto for _, p in corsa.estrazione.pagine}
    if pagine:
        v = valuta_volantini(
            [(a.immagine, a.contenuto, pagine.get(a.immagine)) for _, a in golden.pagine]
        ).totale
        righe.append(
            (
                "Estrazione volantini",
                f"precision {percentuale(v.precision_gate)}, recall {percentuale(v.recall_gate)} "
                f"sulle offerte di {len(golden.pagine)} pagine",
            )
        )
    else:
        righe.append(("Estrazione volantini", "non misurata in questa corsa"))
    if matching is not None and corsa.rigiochi:
        celle = []
        for r in corsa.rigiochi:
            mm = valuta_matching(matching, r)
            celle.append(
                f"`{r.modello}` F1 prodotto {percentuale(mm.prodotto.f1)}, senza modello "
                f"{percentuale(mm.senza_modello / mm.annotate if mm.annotate else None)}"
            )
        righe.append(("Matching", "; ".join(celle)))
    else:
        righe.append(("Matching", "non misurato in questa corsa"))
    if corsa.simulatore is not None:
        magazzino, verdetto, carrello = valuta(corsa.simulatore)
        tutti = next(m for m in magazzino if m.livello == "tutti")
        righe.append(
            (
                "Magazzino",
                f"finito/in casa giusto {percentuale(tutti.accuratezza)} su {tutti.gruppi} "
                f"gruppi di {corsa.simulatore.famiglie} famiglie simulate",
            )
        )
        righe.append(FORECASTING)
        righe.append(
            (
                "Verdetto offerte",
                f"«conviene» precision {percentuale(verdetto.precision)}, recall "
                f"{percentuale(verdetto.recall)}",
            )
        )
        cinque = next((c for c in carrello if c.soglia == 5), carrello[0] if carrello else None)
        righe.append(
            (
                "Carrello",
                "nessuna proposta"
                if cinque is None
                else f"risparmio vero {_euro(cinque.risparmio_vero)} "
                f"({percentuale(cinque.quota_risparmiata)}) alla soglia di {cinque.soglia} €",
            )
        )
    else:
        righe += [
            ("Magazzino", "non misurato in questa corsa"),
            FORECASTING,
            ("Verdetto offerte", "non misurato in questa corsa"),
            ("Carrello", "non misurato in questa corsa"),
        ]
    if golden_chat is not None and corsa.chat:
        righe.append(
            (
                "Chat",
                "; ".join(
                    f"`{m}` {percentuale(media(accuratezze(golden_chat, c)))} corrette "
                    f"({len(c)} giri)"
                    for m, c in sorted(corsa.chat.items())
                ),
            )
        )
    else:
        righe.append(("Chat", "non misurata in questa corsa"))
    return righe


def costruisci_report_finale(
    *,
    oggi: date,
    commit: str,
    golden: GoldenSet,
    matching: GoldenMatching | None,
    golden_chat: GoldenChat | None,
    corsa: Corsa,
    confronti: Sequence[str] = (),
) -> str:
    """Corsa letta → report finale. `confronti`: nomi dei report già versionati da citare."""
    testo = [
        f"# Report eval finale, {oggi.isoformat()}",
        "",
        f"Commit `{commit}`. Golden set versione {golden.testata.versione} "
        f"({len(golden.scontrini)} scontrini, {len(golden.pagine)} pagine di volantino)"
        + (
            f", matching versione {matching.testata.versione} ({matching.righe} righe)"
            if matching
            else ""
        )
        + (
            f", chat versione {golden_chat.versione} ({len(golden_chat.domande)} domande)"
            if golden_chat
            else ""
        )
        + ".",
        "",
        "## Riepilogo",
        "",
        "| Modulo | Risultato |",
        "|---|---|",
        *[
            f"| {modulo} | {esito} |"
            for modulo, esito in _riepilogo(golden, matching, golden_chat, corsa)
        ],
    ]
    if corsa.estrazione.scontrini or corsa.estrazione.pagine:
        testo += _abbassa(
            "Estrazione: scontrini e volantini", costruisci_report(golden, corsa.estrazione, [])
        )
    if matching is not None and corsa.rigiochi:
        testo += _abbassa("Matching", costruisci_report_matching(matching, corsa.rigiochi))
    if corsa.simulatore is not None:
        magazzino, verdetto, carrello = valuta(corsa.simulatore)
        s = corsa.simulatore
        testo += [
            "",
            f"Magazzino, verdetto e carrello: {s.famiglie} famiglie simulate, seme {s.seme}, "
            f"giorno {s.oggi.isoformat()} (ADR 0033), lette con le funzioni della produzione.",
        ]
        testo += _abbassa("Magazzino", "\n".join(sezione_magazzino(magazzino)))
    if corsa.semi:
        testo += ["", *sezione_semi(corsa.semi)]
    testo += ["", "## Forecasting", "", "Non fatto: facoltativo nella SPEC (§5), ADR 0009."]
    if corsa.simulatore is not None:
        testo += _abbassa("Verdetto offerte", "\n".join(sezione_verdetto(verdetto)))
        testo += _abbassa("Carrello", "\n".join(sezione_carrello(carrello)))
        testo += _abbassa("Limiti del simulatore", "\n".join(LIMITI_SIMULATORE[2:]))
    if golden_chat is not None and corsa.chat:
        testo += _abbassa("Chat", costruisci_report_chat_modelli(golden_chat, corsa.chat))
    testo += ["", "## Limiti", "", *[f"- {limite}" for limite in LIMITI]]
    testo += ["", "## Minacce alla validità", "", *[f"- {m}" for m in MINACCE]]
    testo += [
        "",
        "## Confronti tra modelli: equi o no",
        "",
        "| Confronto | Report | Equo | Perché |",
        "|---|---|---|---|",
        *[f"| {c} | `{r}` | {e} | {p} |" for c, r, e, p in CONFRONTI_TRA_MODELLI],
    ]
    costi = costi_per_provider(corsa)
    testo += [
        "",
        "## Costo reale della corsa",
        "",
        "| Provider | USD |",
        "|---|---|",
        *[f"| {p} | {c:.4f} |" for p, c in costi.items()],
        f"| **Totale** | **{sum(costi.values(), Decimal(0)):.4f}** |",
        "",
        "Il simulatore non chiama modelli: costo zero.",
    ]
    if confronti:
        testo += [
            "",
            "## Confronti tra modelli e giri ripetuti",
            "",
            *[f"- [{nome}]({nome})" for nome in confronti],
        ]
    return "\n".join(testo) + "\n"


def confronti_versionati(cartella_report: Path) -> list[str]:
    """I report di confronto già nel repo, esclusi i report finali."""
    return sorted(
        f.name for f in cartella_report.glob("*.md") if f.name.startswith(PREFISSI_CONFRONTI)
    )
