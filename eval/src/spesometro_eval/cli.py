"""Comandi: `scheletro`, `valida`, `report`, `estrai`.

`estrai --tipo {scontrini,pagine,tutti}` sceglie cosa estrarre (default `tutti`). Solo `estrai`
usa la rete (chiama il provider scelto con `VISION_PROVIDER` o `--provider`) e scrive le
predizioni di scontrini e pagine in `data/predizioni/<modello>/`, fuori da git. Gli altri non
toccano modelli né rete.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import anthropic
from mistralai.client.errors import MistralError, NoResponseError
from pydantic import BaseModel
from spesometro_core.errori_estrazione import ErroreEstrazione
from spesometro_core.estrazione_pagina_volantino import estrai_pagina_volantino
from spesometro_core.estrazione_scontrino import estrai_scontrino
from spesometro_core.provider.base import Provider
from spesometro_core.riduzione_immagine import ErroreImmagine

from spesometro_eval.caricamento import (
    CARTELLA_SCONTRINI,
    CARTELLA_VOLANTINI,
    ErroreGolden,
    carica_golden,
    carica_predizioni,
    scheletro_annotazione,
    scheletro_pagina,
    sha256_pagina,
)
from spesometro_eval.modelli import (
    AnnotazionePagina,
    AnnotazioneScontrino,
    PredizionePagina,
    PredizioneScontrino,
)
from spesometro_eval.report import costruisci_report
from spesometro_eval.scorer import SOGLIA_SOMIGLIANZA

RADICE = Path(__file__).resolve().parents[3]
GOLDEN = RADICE / "eval" / "golden"
DATA = RADICE / "data"
REPORTS = RADICE / "eval" / "reports"
PREDIZIONI = DATA / "predizioni"

# Fallimenti attesi di una singola estrazione: si salta lo scontrino. Il resto è un bug e sale.
_ERRORI_DI_ESTRAZIONE = (
    ErroreEstrazione,
    ErroreImmagine,  # anche ErroreScontrinoTroppoLungo
    anthropic.APIError,
    MistralError,
    NoResponseError,
    OSError,  # immagine mancante o illeggibile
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
    for avviso in golden.avvisi:
        print(f"AVVISO {avviso}", file=sys.stderr)
    print(
        f"OK: {len(golden.scontrini)} scontrini, {len(golden.pagine)} pagine, "
        f"golden set versione {golden.testata.versione}"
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


def _crea_provider(nome: str | None) -> Provider:
    from spesometro_core.provider.selezione import crea_provider

    env = dict(os.environ)
    if nome:
        env["VISION_PROVIDER"] = nome
    return crea_provider(env)


def _scrivi(args: argparse.Namespace, modello: str, nome: str, predizione: BaseModel) -> None:
    destinazione = args.out / modello / f"{nome}.json"
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    destinazione.write_text(predizione.model_dump_json(indent=2) + "\n")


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
        try:
            dati = (args.data / annotazione.immagine).read_bytes()
            esito = await estrai_scontrino(provider, dati)
        except _ERRORI_DI_ESTRAZIONE as e:
            # Estrazione fallita: nessuna predizione, nemmeno quella di una corsa precedente.
            (args.out / provider.modello / f"{file.stem}.json").unlink(missing_ok=True)
            print(f"ERRORE {file.stem}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        _scrivi(
            args,
            esito.modello,
            file.stem,
            PredizioneScontrino(
                immagine=annotazione.immagine,
                contenuto=esito.scontrino,
                modello=esito.modello,
                versione_prompt=esito.versione_prompt,
                costo_usd=esito.costo_usd,
                tempo_s=esito.tempo_s,
            ),
        )
        scritte += 1
    for file, pagina in pagine:
        try:
            dati = (args.data / pagina.immagine).read_bytes()
            esito_pagina = await estrai_pagina_volantino(provider, dati)
        except _ERRORI_DI_ESTRAZIONE as e:
            (args.out / provider.modello / f"{file.stem}.json").unlink(missing_ok=True)
            print(f"ERRORE {file.stem}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        _scrivi(
            args,
            esito_pagina.modello,
            file.stem,
            PredizionePagina(
                immagine=pagina.immagine,
                sha256=pagina.sha256,
                contenuto=esito_pagina.pagina,
                modello=esito_pagina.modello,
                versione_prompt=esito_pagina.versione_prompt,
                costo_usd=esito_pagina.costo_usd,
                tempo_s=esito_pagina.tempo_s,
                scartate_per_motivo={
                    motivo.value: n for motivo, n in esito_pagina.scartate_per_motivo.items()
                },
            ),
        )
        scritte += 1
    return scritte


def _estrai(args: argparse.Namespace, provider: Provider | None) -> int:
    golden = carica_golden(args.golden, args.data)
    scontrini = golden.scontrini if args.tipo in ("scontrini", "tutti") else []
    pagine = golden.pagine if args.tipo in ("pagine", "tutti") else []
    scritte = 0
    if scontrini or pagine:
        provider = provider or _crea_provider(args.provider)
        scritte = asyncio.run(_estrai_tutti(args, scontrini, pagine, provider))
    print(
        f"OK: {scritte} predizioni su {len(scontrini)} scontrini e {len(pagine)} pagine "
        f"in {args.out}"
    )
    return 0


def main(argv: Sequence[str] | None = None, *, provider: Provider | None = None) -> int:
    """`provider` è il punto d'iniezione dei test; in uso reale lo sceglie `estrai`."""
    args = _parser().parse_args(argv)
    comandi = {"scheletro": _scheletro, "valida": _valida, "report": _report}
    try:
        if args.comando == "estrai":
            return _estrai(args, provider)
        return comandi[args.comando](args)
    except ErroreGolden as e:
        print(f"ERRORE {e}", file=sys.stderr)
        return 1
