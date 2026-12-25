"""Comandi: `scheletro`, `valida`, `report`, `estrai`, `matching`, `report-matching`, `chat`.

`estrai --tipo {scontrini,pagine,tutti}` sceglie cosa estrarre (default `tutti`). `estrai` e
`matching` usano la rete: `estrai` chiama il provider di visione (`VISION_PROVIDER` o
`--provider`) e scrive le predizioni di scontrini e pagine in `data/predizioni/<modello>/`;
`matching` rigioca il matching col modello di testo (`TEXT_PROVIDER` o `--provider`) in un
Postgres usa e getta in locale (`EVAL_DATABASE_URL` o `--database-url`, mai avviato da qui) e
scrive `data/predizioni/<modello>/matching/rigioco.json`. `chat` fa le domande del golden set
della chat (Mistral o Haiku: `CHAT_PROVIDER` o `--provider`, `--giri N` corse) su un database
usa e getta con la demo seminata (stesso Postgres locale) e scrive risposte e report;
`report-chat` confronta le corse di tutti i modelli. `simulatore` misura magazzino, verdetto e
carrello su famiglie simulate (senza modelli). Per `make eval`: `controlla` (chiavi e Postgres
locale), `spesa` (tetto di spesa) e `report-finale`. Tutto fuori da git, salvo i report. Gli
altri non toccano modelli né rete.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import anthropic
import httpx2
from mistralai.client.errors import MistralError, NoResponseError
from pydantic import BaseModel
from spesometro_core.errori_estrazione import ErroreEstrazione
from spesometro_core.estrazione_pagina_volantino import estrai_pagina_volantino
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.matching_modello import RIGHE_PER_BLOCCO
from spesometro_core.provider.base import Provider
from spesometro_core.riduzione_immagine import ErroreImmagine
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db.demo.scenario import scenario

from spesometro_eval.caricamento import (
    CARTELLA_MATCHING,
    CARTELLA_SCONTRINI,
    CARTELLA_VOLANTINI,
    ErroreGolden,
    carica_golden,
    carica_golden_matching,
    carica_predizioni,
    scheletro_annotazione,
    scheletro_pagina,
    sha256_pagina,
)
from spesometro_eval.corsa_chat import Servizi, corri_su_database_nuovo, leggi_predizioni_chat
from spesometro_eval.corsa_chat import scrivi_predizione as scrivi_predizione_chat
from spesometro_eval.corsa_simulatore import corri_su_database_nuovo as corri_simulatore
from spesometro_eval.corsa_simulatore import scrivi_predizione as scrivi_predizione_simulatore
from spesometro_eval.corsa_simulatore import scrivi_seme
from spesometro_eval.golden_chat import attese as attese_chat
from spesometro_eval.golden_chat import carica_golden_chat
from spesometro_eval.modelli import (
    AnnotazionePagina,
    AnnotazioneScontrino,
    PredizionePagina,
    PredizioneScontrino,
)
from spesometro_eval.provider_openrouter import (
    ErroreOpenRouter,
    ProviderOpenRouter,
    registra_prezzo,
)
from spesometro_eval.report import costruisci_report
from spesometro_eval.report_chat import (
    costruisci_report_chat,
    costruisci_report_chat_modelli,
    valuta_predizione,
)
from spesometro_eval.report_finale import (
    confronti_versionati,
    costi_per_provider,
    costruisci_report_finale,
    leggi_corsa,
)
from spesometro_eval.report_matching import costruisci_report_matching
from spesometro_eval.report_simulatore import costruisci_report_simulatore, sezione_semi
from spesometro_eval.rigioco_matching import (
    OPZIONE_DATABASE,
    VARIABILE_DATABASE,
    ErroreRigioco,
    ProviderMisurato,
    cartelle_con_rigioco,
    leggi_predizione,
    rigioca_su_database_nuovo,
    scontrini_in_ordine,
    scrivi_chiamate,
    scrivi_predizione,
    unisci_scontrini,
    url_del_database,
)
from spesometro_eval.scorer import SOGLIA_SOMIGLIANZA

RADICE = Path(__file__).resolve().parents[3]
GOLDEN = RADICE / "eval" / "golden"
DATA = RADICE / "data"
REPORTS = RADICE / "eval" / "reports"
PREDIZIONI = DATA / "predizioni"
TETTO_EVAL = Decimal("1.00")
"""Tetto di spesa di una corsa di `make eval` (SPEC §5: costo < 1 $ per run)."""
CHIAVI_EVAL = ("ANTHROPIC_API_KEY", "MISTRAL_API_KEY")


class _Esito(Protocol):
    @property
    def modello(self) -> str: ...


# Fallimenti attesi di una singola estrazione: si salta lo scontrino. Il resto è un bug e sale.
_ERRORI_DI_ESTRAZIONE = (
    ErroreEstrazione,
    ErroreImmagine,  # anche ErroreScontrinoTroppoLungo
    anthropic.APIError,
    MistralError,
    NoResponseError,
    ErroreOpenRouter,
    httpx2.TransportError,
    OSError,  # immagine mancante o illeggibile
)

# Errori del servizio del modello durante il rigioco del matching (rete, 429 dopo il backoff):
# il rigioco si ferma senza scrivere la predizione. Il resto è un bug e sale.
_ERRORI_DEL_SERVIZIO = (
    anthropic.APIError,
    MistralError,
    NoResponseError,
    ErroreOpenRouter,
    httpx2.TransportError,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spesometro-eval", description=__doc__)
    sub = parser.add_subparsers(dest="comando", required=True)

    scheletro = sub.add_parser(
        "scheletro", help="crea l'annotazione vuota di uno scontrino o pagina"
    )
    scheletro.add_argument(
        "immagine", help="percorso dentro data/ (es. scontrini/a.jpg) o che inizia con data/"
    )
    scheletro.add_argument("--tipo", choices=["scontrino", "pagina"], default="scontrino")
    scheletro.add_argument("--golden", type=Path, default=GOLDEN)
    scheletro.add_argument("--data", type=Path, default=DATA, help="serve per lo sha256 di pagina")

    valida = sub.add_parser("valida", help="controlla testata e annotazioni del golden set")
    valida.add_argument("--golden", type=Path, default=GOLDEN)
    valida.add_argument("--data", type=Path, default=DATA)

    report = sub.add_parser("report", help="scrive il report markdown da golden set e predizioni")
    report.add_argument("--golden", type=Path, default=GOLDEN)
    report.add_argument("--data", type=Path, default=DATA)
    report.add_argument("--predizioni", type=Path, required=True)
    report.add_argument("--out", type=Path, default=REPORTS)
    report.add_argument(
        "--soglia",
        type=float,
        default=SOGLIA_SOMIGLIANZA,
        help="somiglianza minima del nome per accoppiare due offerte (default %(default)s)",
    )

    estrai = sub.add_parser(
        "estrai", help="estrae scontrini e pagine del golden set col provider (usa la rete)"
    )
    estrai.add_argument(
        "--tipo",
        choices=["scontrini", "pagine", "tutti"],
        default="tutti",
        help="cosa estrarre (default %(default)s)",
    )
    estrai.add_argument("--golden", type=Path, default=GOLDEN)
    estrai.add_argument("--data", type=Path, default=DATA)
    estrai.add_argument(
        "--out",
        type=Path,
        default=PREDIZIONI,
        help="cartella base: le predizioni vanno in <out>/<modello>/ (default %(default)s)",
    )
    estrai.add_argument(
        "--provider",
        help="provider (anthropic, mistral...); se omesso vale VISION_PROVIDER",
    )
    estrai.add_argument("--modello", help=AIUTO_MODELLO)
    estrai.add_argument("--effort", choices=EFFORT_AMMESSI, help=AIUTO_EFFORT)

    matching = sub.add_parser(
        "matching",
        help="rigioca il matching sul golden set in un Postgres usa e getta (usa la rete)",
    )
    matching.add_argument("--golden", type=Path, default=GOLDEN)
    matching.add_argument("--data", type=Path, default=DATA)
    matching.add_argument(
        "--out",
        type=Path,
        default=PREDIZIONI,
        help="cartella base: la predizione va in <out>/<modello>/matching/ (default %(default)s)",
    )
    matching.add_argument(
        "--provider",
        help="modello di testo (anthropic, mistral...); se omesso vale TEXT_PROVIDER",
    )
    matching.add_argument("--modello", help=AIUTO_MODELLO)
    matching.add_argument("--effort", choices=EFFORT_AMMESSI, help=AIUTO_EFFORT)
    matching.add_argument(
        "--righe-per-blocco",
        type=int,
        help="righe mandate al modello in una chiamata (se omesso, quelle dell'app)",
    )
    matching.add_argument(
        "--unisci",
        type=int,
        metavar="RIGHE",
        help="unisce gli scontrini consecutivi della stessa catena fino ad almeno RIGHE righe: "
        "prova gli scontrini lunghi, che nel golden set non ci sono",
    )
    matching.add_argument(
        OPZIONE_DATABASE,
        dest="database_url",
        help=f"URL del Postgres usa e getta, solo in locale; se omesso vale {VARIABILE_DATABASE}",
    )

    report_matching = sub.add_parser(
        "report-matching", help="scrive il report del matching dai rigiochi di uno o più modelli"
    )
    report_matching.add_argument("--golden", type=Path, default=GOLDEN)
    report_matching.add_argument("--data", type=Path, default=DATA)
    report_matching.add_argument(
        "--predizioni",
        type=Path,
        nargs="+",
        help="cartelle dei modelli (data/predizioni/<modello>); se omesso, tutte quelle con un "
        "rigioco del matching",
    )
    report_matching.add_argument("--out", type=Path, default=REPORTS)

    ripetizioni = sub.add_parser(
        "report-ripetizioni",
        help="media e dispersione delle metriche su più giri per modello (data/ripetizioni/)",
    )
    ripetizioni.add_argument("--golden", type=Path, default=GOLDEN)
    ripetizioni.add_argument("--data", type=Path, default=DATA)
    ripetizioni.add_argument(
        "--giri",
        type=Path,
        nargs="+",
        help="cartelle dei giri; se omesso, tutte le data/ripetizioni/giro-*",
    )
    ripetizioni.add_argument("--out", type=Path, default=REPORTS)
    ripetizioni.add_argument(
        "--etichetta", default="", help="suffisso del nome del report (es. effort-high)"
    )
    chat = sub.add_parser(
        "chat",
        help="fa le domande del golden set della chat su un Postgres usa e getta (usa la rete)",
    )
    chat.add_argument("--golden", type=Path, default=GOLDEN)
    chat.add_argument(
        "--out",
        type=Path,
        default=PREDIZIONI,
        help="cartella base: le risposte vanno in <out>/<modello>/chat/ (default %(default)s)",
    )
    chat.add_argument("--report", type=Path, default=REPORTS, help="cartella del report")
    chat.add_argument(
        OPZIONE_DATABASE,
        dest="database_url",
        help=f"server Postgres locale (o {VARIABILE_DATABASE})",
    )
    chat.add_argument("--oggi", type=date.fromisoformat, help="giorno del seed, AAAA-MM-GG")
    chat.add_argument(
        "--provider",
        choices=("mistral", "anthropic"),
        help="modello della chat (default: CHAT_PROVIDER, altrimenti mistral)",
    )
    chat.add_argument(
        "--giri",
        type=int,
        default=1,
        help="corse indipendenti; con più di una le risposte vanno in <modello>/chat/giro-<n>/",
    )

    sim = sub.add_parser(
        "simulatore",
        help="famiglie simulate su un Postgres usa e getta: magazzino, verdetto, carrello",
    )
    sim.add_argument("--seme", type=int, default=1)
    sim.add_argument("--famiglie", type=int, default=20)
    sim.add_argument(
        "--semi",
        type=int,
        default=1,
        help="semi consecutivi da --seme (media e deviazione nel report; ognuno in semi/)",
    )
    sim.add_argument("--oggi", type=date.fromisoformat, help="giorno della corsa, AAAA-MM-GG")
    sim.add_argument(
        "--out", type=Path, default=DATA / "simulatore", help="cartella degli esiti (fuori da git)"
    )
    sim.add_argument("--report", type=Path, default=REPORTS, help="cartella del report")
    sim.add_argument(
        OPZIONE_DATABASE,
        dest="database_url",
        help=f"server Postgres locale (o {VARIABILE_DATABASE})",
    )

    report_chat = sub.add_parser(
        "report-chat", help="confronta le corse della chat di tutti i modelli (senza rete)"
    )
    report_chat.add_argument("--golden", type=Path, default=GOLDEN)
    report_chat.add_argument(
        "--predizioni", type=Path, default=PREDIZIONI, help="cartella base delle risposte"
    )
    report_chat.add_argument("--out", type=Path, default=REPORTS, help="cartella del report")

    controlla = sub.add_parser(
        "controlla", help="prima di make eval: chiavi Anthropic e Mistral e Postgres locale"
    )
    controlla.add_argument(OPZIONE_DATABASE, dest="database_url")

    spesa = sub.add_parser(
        "spesa", help="somma il costo di una corsa di make eval; errore oltre il tetto"
    )
    spesa.add_argument("--predizioni", type=Path, required=True, help="data/eval-finale/<data>")
    spesa.add_argument(
        "--tetto", type=Decimal, default=TETTO_EVAL, help="USD (default %(default)s)"
    )

    finale = sub.add_parser("report-finale", help="report finale unico di make eval (senza rete)")
    finale.add_argument("--predizioni", type=Path, required=True, help="data/eval-finale/<data>")
    finale.add_argument("--golden", type=Path, default=GOLDEN)
    finale.add_argument("--data", type=Path, default=DATA)
    finale.add_argument("--out", type=Path, default=REPORTS)
    finale.add_argument("--commit", default="n/d")
    finale.add_argument("--oggi", type=date.fromisoformat, help="data del report, AAAA-MM-GG")

    return parser


def _dentro_data(immagine: str, data: Path) -> str:
    """Accetta anche `data/raw/...` o un percorso assoluto: restituisce il percorso dentro data/."""
    percorso = Path(immagine)
    try:
        return (Path.cwd() / percorso).resolve().relative_to(data.resolve()).as_posix()
    except ValueError:
        return immagine


def _nome_scheletro(immagine: str, pagina: bool) -> str:
    """Le pagine hanno nomi ripetuti (`page_005.webp` in ogni volantino): catena e cartella
    del volantino entrano nel nome del file."""
    senza_estensione = Path(immagine).with_suffix("")
    parti = senza_estensione.parts[-3:] if pagina else (senza_estensione.name,)
    return "_".join(parti) + ".json"


def _scheletro(args: argparse.Namespace) -> int:
    pagina = args.tipo == "pagina"
    immagine = _dentro_data(args.immagine, args.data)
    cartella = CARTELLA_VOLANTINI if pagina else CARTELLA_SCONTRINI
    destinazione = args.golden / cartella / _nome_scheletro(immagine, pagina)
    if destinazione.exists():
        raise ErroreGolden(f"{destinazione}: esiste già, non la sovrascrivo")
    testo = (
        scheletro_pagina(immagine, sha256_pagina(args.data, immagine))
        if pagina
        else scheletro_annotazione(immagine)
    )
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    destinazione.write_text(testo)
    print(destinazione)
    return 0


def _valida(args: argparse.Namespace) -> int:
    golden = carica_golden(args.golden, args.data)
    matching = carica_golden_matching(args.golden, golden.scontrini)
    for avviso in golden.avvisi:
        print(f"AVVISO {avviso}", file=sys.stderr)
    print(
        f"OK: {len(golden.scontrini)} scontrini, {len(golden.pagine)} pagine, "
        f"golden set versione {golden.testata.versione}"
    )
    if matching is not None:
        stato = ", precompilato" if matching.testata.precompilato else ""
        print(
            f"OK: matching versione {matching.testata.versione}{stato}: "
            f"{matching.righe} righe, {len(matching.coppie)} coppie"
        )
    return 0


def _report(args: argparse.Namespace) -> int:
    golden = carica_golden(args.golden, args.data)
    predizioni = carica_predizioni(args.predizioni)
    annotate = {a.immagine for _, a in [*golden.scontrini, *golden.pagine]}
    avvisi = golden.avvisi + [
        f"{f}: predizione senza annotazione per {p.immagine}"
        for f, p in [*predizioni.scontrini, *predizioni.pagine]
        if p.immagine not in annotate
    ]
    for avviso in avvisi:
        print(f"AVVISO {avviso}", file=sys.stderr)
    args.out.mkdir(parents=True, exist_ok=True)
    destinazione = args.out / f"report-golden-{golden.testata.versione}-{date.today()}.md"
    destinazione.write_text(costruisci_report(golden, predizioni, avvisi, args.soglia))
    print(destinazione)
    return 0


AIUTO_MODELLO = (
    "solo con anthropic, per i confronti dell'eval: modello Claude al posto di quello pinnato "
    "(es. claude-sonnet-5-5); serve una voce nel listino"
)


EFFORT_AMMESSI = ["low", "medium", "high", "xhigh", "max"]
AIUTO_EFFORT = "solo con anthropic, per i confronti dell'eval: effort al posto di quello pinnato"


def _provider_openrouter(modello: str | None) -> Provider:
    """`--provider openrouter`: solo eval, con `--modello <id OpenRouter>` a listino."""
    from spesometro_core.provider.listino import LISTINO

    from spesometro_eval.provider_openrouter import nome_modello

    chiave = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not chiave:
        raise ErroreRigioco("OPENROUTER_API_KEY mancante: serve per --provider openrouter")
    if not modello:
        raise ErroreRigioco("--provider openrouter vuole --modello (es. google/gemini-...)")
    if nome_modello(modello) not in LISTINO:
        registra_prezzo(modello)
    return ProviderOpenRouter(chiave, modello)


def _scegli_provider(
    args: argparse.Namespace, provider: Provider | None, crea: Callable[[str | None], Provider]
) -> Provider:
    if provider is not None:
        return _con_modello(provider, args.modello, args.effort)
    if args.provider == "openrouter":
        return _provider_openrouter(args.modello)
    return _con_modello(crea(args.provider), args.modello, args.effort)


def _con_modello(provider: Provider, modello: str | None, effort: str | None = None) -> Provider:
    """Il provider col modello e l'effort chiesti da `--modello` ed `--effort`; l'app non passa
    mai di qui."""
    if not effort and (not modello or modello == provider.modello):
        return provider
    from spesometro_core.provider.anthropic_provider import ProviderAnthropic
    from spesometro_core.provider.listino import LISTINO

    if not isinstance(provider, ProviderAnthropic):
        raise ErroreRigioco(
            f"--modello ed --effort valgono solo col provider anthropic, non con {provider.modello}"
        )
    modello = modello or provider.modello
    if modello not in LISTINO:
        raise ErroreRigioco(f"--modello {modello}: manca la voce nel listino dei prezzi")
    return ProviderAnthropic(
        os.environ.get("ANTHROPIC_API_KEY"), modello=modello, effort=effort or provider.effort
    )


def _crea_provider(nome: str | None) -> Provider:
    from spesometro_core.provider.selezione import crea_provider

    env = dict(os.environ)
    if nome:
        env["VISION_PROVIDER"] = nome
    return crea_provider(env)


def _scrivi_predizione(cartella_base: Path, modello: str, nome: str, predizione: BaseModel) -> None:
    destinazione = cartella_base / modello / f"{nome}.json"
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    destinazione.write_text(predizione.model_dump_json(indent=2) + "\n")


async def _estrai_e_scrivi[E: _Esito](
    args: argparse.Namespace,
    provider: Provider,
    file: Path,
    immagine: str,
    estrai: Callable[[Provider, bytes], Awaitable[E]],
    predizione_di: Callable[[E], BaseModel],
) -> bool:
    """Estrae una immagine e ne scrive la predizione; False se l'estrazione è fallita."""
    try:
        dati = (args.data / immagine).read_bytes()
        esito = await estrai(provider, dati)
    except _ERRORI_DI_ESTRAZIONE as e:
        # Estrazione fallita: nessuna predizione, nemmeno quella di una corsa precedente.
        (args.out / provider.modello / f"{file.stem}.json").unlink(missing_ok=True)
        print(f"ERRORE {file.stem}: {type(e).__name__}: {e}", file=sys.stderr)
        return False
    _scrivi_predizione(args.out, esito.modello, file.stem, predizione_di(esito))
    return True


async def _estrai_tutti(
    args: argparse.Namespace,
    scontrini: list[tuple[Path, AnnotazioneScontrino]],
    pagine: list[tuple[Path, AnnotazionePagina]],
    provider: Provider,
) -> int:
    # Un solo event loop per tutta la corsa: i client dei provider non sopravvivono al loro loop.
    # Scontrini e pagine in sequenza.
    scritte = 0
    for file, annotazione in scontrini:
        scritte += await _estrai_e_scrivi(
            args,
            provider,
            file,
            annotazione.immagine,
            estrai_scontrino,
            lambda esito, a=annotazione: PredizioneScontrino(
                immagine=a.immagine,
                contenuto=esito.scontrino,
                modello=esito.modello,
                versione_prompt=esito.versione_prompt,
                costo_usd=esito.costo_usd,
                tempo_s=esito.tempo_s,
            ),
        )
    for file, pagina in pagine:
        scritte += await _estrai_e_scrivi(
            args,
            provider,
            file,
            pagina.immagine,
            estrai_pagina_volantino,
            lambda esito, p=pagina: PredizionePagina(
                immagine=p.immagine,
                sha256=p.sha256,
                contenuto=esito.pagina,
                modello=esito.modello,
                versione_prompt=esito.versione_prompt,
                costo_usd=esito.costo_usd,
                tempo_s=esito.tempo_s,
                scartate_per_motivo=esito.scartate_per_motivo,
            ),
        )
    return scritte


def _vuole(args: argparse.Namespace, tipo: str) -> bool:
    """`--tipo` chiede questo tipo di elemento (`tutti` li chiede entrambi)."""
    return args.tipo in (tipo, "tutti")


def _estrai(args: argparse.Namespace, provider: Provider | None) -> int:
    golden = carica_golden(args.golden, args.data)
    scontrini = golden.scontrini if _vuole(args, "scontrini") else []
    pagine = golden.pagine if _vuole(args, "pagine") else []
    scritte = 0
    if scontrini or pagine:
        provider = _scegli_provider(args, provider, _crea_provider)
        scritte = asyncio.run(_estrai_tutti(args, scontrini, pagine, provider))
    print(
        f"OK: {scritte} predizioni su {len(scontrini)} scontrini e {len(pagine)} pagine "
        f"in {args.out}"
    )
    return 0


def _crea_provider_testo(nome: str | None) -> Provider:
    from spesometro_core.provider.selezione import (
        ErroreConfigurazioneProvider,
        crea_provider_testo,
    )

    env = dict(os.environ)
    if nome:
        env["TEXT_PROVIDER"] = nome
    try:
        return crea_provider_testo(env)
    except ErroreConfigurazioneProvider as e:
        raise ErroreRigioco(f"{e} (modello di testo da --provider o TEXT_PROVIDER)") from None


def _matching(args: argparse.Namespace, provider: Provider | None) -> int:
    """Prima i controlli (URL, provider, golden set), poi il rigioco: se falliscono, nulla si
    scrive."""
    url = url_del_database(args.database_url, os.environ)
    provider = _scegli_provider(args, provider, _crea_provider_testo)
    scontrini = scontrini_in_ordine(carica_golden(args.golden, args.data).scontrini)
    if args.unisci:
        scontrini = unisci_scontrini(scontrini, args.unisci)
    misurato = ProviderMisurato(provider)
    try:
        predizione = rigioca_su_database_nuovo(
            url,
            misurato,
            scontrini,
            righe_per_blocco=args.righe_per_blocco or RIGHE_PER_BLOCCO,
        )
    except _ERRORI_DEL_SERVIZIO as e:
        raise ErroreRigioco(
            f"rigioco interrotto, nessuna predizione scritta: {type(e).__name__}: {e}"
        ) from e
    destinazione = scrivi_predizione(args.out, predizione)
    scrivi_chiamate(destinazione, misurato.chiamate)
    print(
        f"OK: {len(predizione.righe)} righe di {len(scontrini)} scontrini, "
        f"costo {predizione.costo_usd} USD, in {destinazione}"
    )
    return 0


def _report_matching(args: argparse.Namespace) -> int:
    golden = carica_golden(args.golden, args.data)
    matching = carica_golden_matching(args.golden, golden.scontrini)
    if matching is None:
        raise ErroreGolden(f"{args.golden / CARTELLA_MATCHING}: golden set del matching mancante")
    cartelle = args.predizioni or cartelle_con_rigioco(PREDIZIONI)
    if not cartelle:
        raise ErroreGolden(f"{PREDIZIONI}: nessun rigioco del matching (prima il comando matching)")
    predizioni = [leggi_predizione(c) for c in cartelle]
    args.out.mkdir(parents=True, exist_ok=True)
    destinazione = args.out / f"report-matching-{matching.testata.versione}-{date.today()}.md"
    destinazione.write_text(costruisci_report_matching(matching, predizioni))
    print(destinazione)
    return 0


def _report_ripetizioni(args: argparse.Namespace) -> int:
    from spesometro_eval.ripetizioni import costruisci_report_ripetizioni, leggi_giri

    golden = carica_golden(args.golden, args.data)
    matching = carica_golden_matching(args.golden, golden.scontrini)
    giri = args.giri or sorted((args.data / "ripetizioni").glob("giro-*"))
    if not giri:
        raise ErroreGolden(f"{args.data / 'ripetizioni'}: nessun giro")
    per_modello = leggi_giri(giri)
    args.out.mkdir(parents=True, exist_ok=True)
    suffisso = f"-{args.etichetta}" if args.etichetta else ""
    nome = f"report-ripetizioni-{golden.testata.versione}-{date.today()}{suffisso}.md"
    destinazione = args.out / nome
    destinazione.write_text(costruisci_report_ripetizioni(golden, matching, per_modello))
    print(destinazione)
    return 0


def _servizi_chat(nome_provider: str | None) -> Servizi:
    """Il modello della chat da `--provider` o `CHAT_PROVIDER`; gli embedding sempre Mistral
    (precisazione dell'ADR 0031)."""
    chiave = os.environ.get("MISTRAL_API_KEY", "").strip()
    if not chiave:
        raise ErroreRigioco("manca MISTRAL_API_KEY: la chat usa sempre gli embedding Mistral")
    from spesometro_core.provider.mistral_provider import ProviderMistral
    from spesometro_core.provider.selezione import (
        VARIABILE_PROVIDER_CHAT,
        ErroreConfigurazioneProvider,
        crea_provider_chat,
    )

    ambiente = dict(os.environ)
    if nome_provider:
        ambiente[VARIABILE_PROVIDER_CHAT] = nome_provider
    try:
        provider = crea_provider_chat(ambiente)
    except ErroreConfigurazioneProvider as e:
        raise ErroreRigioco(str(e)) from None
    return Servizi(provider, ProviderMistral(chiave))


def _chat(args: argparse.Namespace, servizi: Servizi | None) -> int:
    """Prima i controlli (URL, chiave, golden set), poi la corsa: se falliscono, nulla si
    scrive."""
    url = url_del_database(args.database_url, os.environ)
    golden = carica_golden_chat(args.golden)
    oggi = args.oggi or oggi_in_italia()
    attese_chat(golden, scenario(oggi))  # golden set valido per questo giorno
    if args.giri < 1:
        raise ErroreRigioco("--giri deve essere almeno 1")
    # Client nuovi a ogni corsa: ogni corsa ha il suo event loop, e i client degli SDK non
    # sopravvivono al loro loop (con lo stesso client la seconda corsa fallisce).
    nuovi = servizi is None
    servizi = servizi or _servizi_chat(args.provider)
    for giro in range(1, args.giri + 1):
        if nuovi and giro > 1:
            servizi = _servizi_chat(args.provider)
        try:
            predizione = corri_su_database_nuovo(url, golden, oggi=oggi, servizi=servizi)
        except _ERRORI_DEL_SERVIZIO as e:
            raise ErroreRigioco(
                f"corsa {giro} interrotta, nessuna risposta scritta per questa corsa: "
                f"{type(e).__name__}: {e}"
            ) from e
        if args.giri == 1:
            risposte = scrivi_predizione_chat(args.out, predizione)
            args.report.mkdir(parents=True, exist_ok=True)
            report = args.report / f"report-chat-{golden.versione}-{date.today()}.md"
            report.write_text(costruisci_report_chat(golden, predizione))
            destinazioni = f"risposte in {risposte}, report in {report}"
        else:
            risposte = scrivi_predizione_chat(args.out, predizione, giro=giro)
            destinazioni = f"risposte in {risposte}"
        _, m = valuta_predizione(golden, predizione)
        print(f"OK: {m.corrette}/{m.domande} corrette, costo {m.costo_usd} USD, {destinazioni}")
    return 0


def _simulatore(args: argparse.Namespace) -> int:
    url = url_del_database(args.database_url, os.environ)
    if args.famiglie < 1:
        raise ErroreRigioco("--famiglie deve essere almeno 1")
    if args.semi < 1:
        raise ErroreRigioco("--semi deve essere almeno 1")
    oggi = args.oggi or oggi_in_italia()
    predizioni = [
        corri_simulatore(url, seme=seme, n=args.famiglie, oggi=oggi)
        for seme in range(args.seme, args.seme + args.semi)
    ]
    # Il primo seme resta al solito posto (lo legge il report finale); con più semi ognuno
    # anche in `semi/seme-<k>/`.
    esiti = scrivi_predizione_simulatore(args.out, predizioni[0])
    testo = costruisci_report_simulatore(predizioni[0])
    if args.semi > 1:
        for predizione in predizioni:
            scrivi_seme(args.out, predizione)
        testo += "\n" + "\n".join(sezione_semi(predizioni)) + "\n"
    args.report.mkdir(parents=True, exist_ok=True)
    report = args.report / f"report-simulatore-{oggi.isoformat()}.md"
    report.write_text(testo)
    semi = f", {args.semi} semi" if args.semi > 1 else ""
    print(f"OK: {args.famiglie} famiglie{semi}, esiti in {esiti}, report in {report}")
    return 0


def _controlla(args: argparse.Namespace) -> int:
    mancanti = [k for k in CHIAVI_EVAL if not os.environ.get(k, "").strip()]
    if mancanti:
        raise ErroreRigioco(
            f"mancano {', '.join(mancanti)}: incollale con export prima di make eval"
        )
    url_del_database(args.database_url, os.environ)
    print("OK: chiavi presenti, Postgres locale")
    return 0


def _spesa(args: argparse.Namespace) -> int:
    costi = costi_per_provider(leggi_corsa(args.predizioni))
    totale = sum(costi.values(), Decimal(0))
    dettaglio = ", ".join(f"{p} {c:.4f}" for p, c in costi.items()) or "nessuna"
    if totale > args.tetto:
        raise ErroreRigioco(
            f"spesa {totale:.4f} USD oltre il tetto di {args.tetto} USD ({dettaglio}): mi fermo"
        )
    print(f"OK: spesa {totale:.4f} USD su {args.tetto} ({dettaglio})")
    return 0


def _report_finale(args: argparse.Namespace) -> int:
    golden = carica_golden(args.golden, args.data)
    matching = carica_golden_matching(args.golden, golden.scontrini)
    golden_chat = carica_golden_chat(args.golden)
    oggi = args.oggi or date.today()
    testo = costruisci_report_finale(
        oggi=oggi,
        commit=args.commit,
        golden=golden,
        matching=matching,
        golden_chat=golden_chat,
        corsa=leggi_corsa(args.predizioni),
        confronti=confronti_versionati(args.out),
    )
    args.out.mkdir(parents=True, exist_ok=True)
    destinazione = args.out / f"report-finale-{oggi.isoformat()}.md"
    destinazione.write_text(testo)
    print(destinazione)
    return 0


def _report_chat(args: argparse.Namespace) -> int:
    golden = carica_golden_chat(args.golden)
    per_modello = leggi_predizioni_chat(args.predizioni)
    if not per_modello:
        raise ErroreGolden(f"{args.predizioni}: nessuna corsa della chat")
    args.out.mkdir(parents=True, exist_ok=True)
    destinazione = args.out / f"report-chat-{golden.versione}-{date.today()}-modelli.md"
    destinazione.write_text(costruisci_report_chat_modelli(golden, per_modello))
    print(destinazione)
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    provider: Provider | None = None,
    servizi_chat: Servizi | None = None,
) -> int:
    """`provider` e `servizi_chat` sono i punti d'iniezione dei test; in uso reale li scelgono
    `estrai`, `matching` e `chat`."""
    args = _parser().parse_args(argv)
    comandi = {
        "scheletro": _scheletro,
        "valida": _valida,
        "report": _report,
        "report-matching": _report_matching,
        "report-ripetizioni": _report_ripetizioni,
        "report-chat": _report_chat,
        "simulatore": _simulatore,
        "controlla": _controlla,
        "spesa": _spesa,
        "report-finale": _report_finale,
    }
    try:
        if args.comando == "estrai":
            return _estrai(args, provider)
        if args.comando == "matching":
            return _matching(args, provider)
        if args.comando == "chat":
            return _chat(args, servizi_chat)
        return comandi[args.comando](args)
    except (ErroreGolden, ErroreRigioco) as e:
        print(f"ERRORE {e}", file=sys.stderr)
        return 1
