"""Estrazione di uno scontrino: dai byte della foto a uno scontrino validato (SPEC §3.1, §3.2).

Flusso: fette -> `Provider` (prompt + schema) -> redazione del JSON -> validazione Pydantic ->
discrepanza. Si ferma al JSON validato: niente database, coda o Storage. Uno scontrino per
richiesta. Il modulo non importa nessun SDK: il `Provider` gli arriva da fuori.
"""

import asyncio
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import cast

from pydantic import ValidationError

from spesometro_core.errori_estrazione import (
    OutputNonValido,
    RifiutoDelModello,
    RispostaTroncata,
    Violazione,
)
from spesometro_core.provider.base import MotivoArresto, Provider, RispostaProvider, Turno
from spesometro_core.provider.listino import costo_usd
from spesometro_core.redazione import Json, redigi
from spesometro_core.riduzione_immagine import fette_scontrino
from spesometro_core.scontrino import Scontrino, discrepanza_somma_totale, json_schema_scontrino

# Etichetta che cambia a ogni modifica del prompt o dei parametri di un provider (SPEC §3.2):
# finisce nell'esito, nelle predizioni dell'eval e nelle tracce.
VERSIONE_PROMPT = "scontrino-v2"

# Le frasi sono coperte da `eval/tests/test_prompt_scontrino.py`, che le confronta con le regole
# di `eval/COME_ANNOTARE.md`: cambiando una regola nella guida va cambiata anche qui.
PROMPT_SCONTRINO = """\
Leggi lo scontrino di un supermercato italiano nelle immagini e restituisci i suoi dati nel \
formato JSON richiesto. Le immagini sono le fette di un solo scontrino, in ordine dall'alto in \
basso, e si sovrappongono: una riga ripetuta in due fette consecutive è la stessa riga e va \
contata una volta sola.

Regole:
- `prezzo` è il totale della riga prima dello sconto, non il prezzo dopo lo sconto.
- Lo sconto di riga va sulla riga a cui appartiene (campo `sconto` di quella riga).
- Un buono o uno sconto non legato a una riga va in `sconti_scontrino`, non come riga.
- Gli importi di sconto (`sconto` di riga e `importo` in `sconti_scontrino`) sono sempre positivi, \
anche se sullo scontrino sono stampati col segno meno.
- `quantita` è in pezzi; per i prodotti a peso è in kg (per esempio 1,250 per 1,250 kg).
- I resi e i vuoti a rendere sono righe con `prezzo` negativo.
- `data` e `ora` restano `null` se non si leggono con certezza: non dedurle mai.
- `catena` è `lidl`, `eurospin` o `coop`; per ogni altra insegna è `altra`.
- Non estrarre dati di pagamento, di carta o di fidelity: nessun numero di carta, di tessera o \
codice fiscale, in nessun campo.
- Copia `testo_grezzo` come stampato; non inventare righe e non correggere i prezzi.
"""


@dataclass(frozen=True)
class EsitoEstrazione:
    scontrino: Scontrino  # validato, già redatto
    estrazione_grezza: Mapping[str, Json]  # il JSON del modello dopo la redazione
    modello: str
    versione_prompt: str
    discrepanza: Decimal  # 0 = la somma delle righe torna col totale
    tentativi: int
    conteggi_redazione: dict[str, int]  # per tipo ("PAN", "CF", "FIDELITY"), solo n > 0
    costo_usd: Decimal  # somma di tutti i tentativi
    tempo_s: float  # orologio, dall'ingresso all'esito
    motivo_arresto: MotivoArresto  # dell'ultima risposta


async def estrai_scontrino(provider: Provider, dati: bytes) -> EsitoEstrazione:
    """Un'estrazione e, se la somma delle righe non torna al centesimo, un solo retry.

    Il retry resta nella stessa conversazione: stesse fette, JSON del primo tentativo e il messaggio
    con somma e totale. Se la discrepanza resta, l'esito la dichiara; mai un secondo retry.
    """
    inizio = time.perf_counter()
    fette = await asyncio.to_thread(fette_scontrino, dati)
    immagini = [fetta.jpeg for fetta in fette]
    schema = json_schema_scontrino()

    risposta = await provider.genera(immagini, PROMPT_SCONTRINO, schema)
    costo = _costo_risposta(risposta)
    esito = _esito(risposta, tentativi=1, costo=costo, inizio=inizio)
    if esito.discrepanza == 0:
        return esito

    messaggio = _messaggio_discrepanza(esito.scontrino, esito.discrepanza)
    risposta = await provider.genera(
        immagini,
        PROMPT_SCONTRINO,
        schema,
        (Turno("assistant", risposta.testo_json), Turno("user", messaggio)),
    )
    costo += _costo_risposta(risposta)
    return _esito(risposta, tentativi=2, costo=costo, inizio=inizio)


def _messaggio_discrepanza(scontrino: Scontrino, discrepanza: Decimal) -> str:
    somma = scontrino.totale + discrepanza
    return f"somma {_euro(somma)}, totale {_euro(scontrino.totale)}: cerca righe sconto"


def _euro(importo: Decimal) -> str:
    return f"{importo:.2f}".replace(".", ",")


def _costo_risposta(risposta: RispostaProvider) -> Decimal:
    return costo_usd(risposta.modello, risposta.token_ingresso, risposta.token_uscita)


def _esito(
    risposta: RispostaProvider, *, tentativi: int, costo: Decimal, inizio: float
) -> EsitoEstrazione:
    # Prima il motivo di arresto, poi il JSON: un rifiuto o una risposta tagliata non sono mai
    # un risultato, anche se il testo per caso si legge.
    if risposta.motivo_arresto is MotivoArresto.RIFIUTO:
        raise RifiutoDelModello(
            json_grezzo=_json_redatto(risposta.testo_json), costo_usd=costo, tentativi=tentativi
        )
    if risposta.motivo_arresto is MotivoArresto.TRONCATA:
        raise RispostaTroncata(
            json_grezzo=_json_redatto(risposta.testo_json), costo_usd=costo, tentativi=tentativi
        )
    try:
        dati = cast(Json, json.loads(risposta.testo_json))
    except ValueError:
        raise OutputNonValido(
            (Violazione("", "json_invalid"),),
            json_grezzo=None,
            costo_usd=costo,
            tentativi=tentativi,
        ) from None
    redatto = redigi(dati)
    grezzo = cast(Mapping[str, Json], redatto.dati) if isinstance(redatto.dati, dict) else None
    try:
        scontrino = Scontrino.model_validate(redatto.dati)
    except ValidationError as errore:
        # `from None`: la ValidationError porta i valori di ingresso, che non devono uscire.
        raise OutputNonValido(
            _violazioni(errore), json_grezzo=grezzo, costo_usd=costo, tentativi=tentativi
        ) from None
    return EsitoEstrazione(
        scontrino=scontrino,
        estrazione_grezza=cast(Mapping[str, Json], redatto.dati),
        modello=risposta.modello,
        versione_prompt=VERSIONE_PROMPT,
        discrepanza=discrepanza_somma_totale(scontrino),
        tentativi=tentativi,
        conteggi_redazione=dict(redatto.conteggi),
        costo_usd=costo,
        tempo_s=time.perf_counter() - inizio,
        motivo_arresto=risposta.motivo_arresto,
    )


def _json_redatto(testo: str) -> Mapping[str, Json] | None:
    """Il JSON di una risposta che non è un risultato, se si legge, redatto; altrimenti None."""
    try:
        dati = json.loads(testo)
    except ValueError:
        return None
    if not isinstance(dati, dict):
        return None
    return cast(Mapping[str, Json], redigi(cast(Json, dati)).dati)


def _violazioni(errore: ValidationError) -> tuple[Violazione, ...]:
    return tuple(
        Violazione(".".join(str(parte) for parte in dettaglio["loc"]), dettaglio["type"])
        for dettaglio in errore.errors(
            include_url=False, include_context=False, include_input=False
        )
    )
