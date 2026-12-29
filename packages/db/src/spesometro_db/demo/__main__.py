"""Comando del ripristino dell'account demo (ADR 0028).

Uso: `uv run python -m spesometro_db.demo <uuid-account-demo> [--oggi AAAA-MM-GG]
[--conferma-estranei N] [--conferma-caricamenti N]`
(connessione via `DATABASE_URL`, session pooler 5432: ADR 0001). Parte solo se la variabile
`DEMO_USER_ID` è impostata e coincide con l'argomento: l'account personale non si tocca.
"""

import argparse
import asyncio
import os
import sys
import uuid
from collections.abc import Sequence
from datetime import date

from spesometro_core.scontrino import oggi_in_italia

from spesometro_db.demo.seed import (
    CaricamentiDaConfermare,
    HaCollegamenti,
    NonSembraLaDemo,
    Riepilogo,
    ripristina_demo,
)
from spesometro_db.engine import create_engine, create_session_factory

VARIABILE_DEMO = "DEMO_USER_ID"


def _errore(messaggio: str) -> int:
    print(f"Errore: {messaggio}", file=sys.stderr)
    return 2


async def _ripristina(
    user_id: uuid.UUID,
    oggi: date,
    estranei_confermati: int | None,
    caricamenti_confermati: int | None,
) -> Riepilogo:
    engine = create_engine(pool_size=1)
    try:
        return await ripristina_demo(
            create_session_factory(engine),
            user_id=user_id,
            oggi=oggi,
            estranei_confermati=estranei_confermati,
            caricamenti_confermati=caricamenti_confermati,
        )
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="spesometro_db.demo",
        description="Cancella e riscrive lo storico sintetico dell'account demo.",
    )
    parser.add_argument("user_id", help="UUID dell'account demo (uguale a DEMO_USER_ID)")
    parser.add_argument("--oggi", help="giorno del seed, AAAA-MM-GG (default: oggi in Italia)")
    parser.add_argument(
        "--conferma-estranei",
        type=int,
        metavar="N",
        help="procede anche con N gruppi fuori dallo scenario: N è il numero esatto riportato "
        "dal rifiuto «non sembra l'account demo»",
    )
    parser.add_argument(
        "--conferma-caricamenti",
        type=int,
        metavar="N",
        help="procede anche se sull'account sono stati caricati scontrini o volantini: N è il "
        "numero esatto riportato dal rifiuto",
    )
    args = parser.parse_args(argv)
    try:
        user_id = uuid.UUID(args.user_id)
    except ValueError:
        return _errore(f"'{args.user_id}' non è un UUID valido.")
    demo = os.environ.get(VARIABILE_DEMO, "").strip()
    if not demo:
        return _errore(f"{VARIABILE_DEMO} non è impostata: nessuna modifica.")
    try:
        demo_id = uuid.UUID(demo)
    except ValueError:
        return _errore(f"{VARIABILE_DEMO} non è un UUID valido: nessuna modifica.")
    if demo_id != user_id:
        return _errore(f"l'UUID non coincide con {VARIABILE_DEMO}: nessuna modifica.")
    try:
        oggi = oggi_in_italia() if args.oggi is None else date.fromisoformat(args.oggi)
    except ValueError:
        return _errore(f"'{args.oggi}' non è una data AAAA-MM-GG.")
    try:
        r = asyncio.run(
            _ripristina(user_id, oggi, args.conferma_estranei, args.conferma_caricamenti)
        )
    except NonSembraLaDemo as e:
        return _errore(
            f"l'utente {user_id} ha {e.estranei} gruppi che non vengono dallo scenario demo: "
            f"non sembra l'account demo. Controlla {VARIABILE_DEMO} (usa `railway run`). "
            "Nessuna modifica. Se è davvero la demo, usata da più persone, rilancia con "
            f"`--conferma-estranei {e.estranei}`."
        )
    except HaCollegamenti:
        return _errore(
            f"l'utente {user_id} ha un assistente collegato, e la demo non può averne: non è "
            f"l'account demo. Controlla {VARIABILE_DEMO} (usa `railway run`). Nessuna modifica."
        )
    except CaricamentiDaConfermare as e:
        return _errore(
            f"sull'account {user_id} ci sono {e.caricamenti} caricamenti di scontrini o "
            "volantini, e il ripristino li cancella. Nessuna modifica. Se è la demo, rilancia "
            f"con `--conferma-caricamenti {e.caricamenti}`."
        )
    print(
        f"Demo ripristinata al {oggi.isoformat()}: {r.gruppi} gruppi, {r.scontrini} scontrini, "
        f"{r.righe} righe, {r.offerte} offerte, {r.da_comprare} gruppi da comprare."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
