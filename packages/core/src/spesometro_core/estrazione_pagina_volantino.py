"""Estrazione di una pagina di volantino: dai byte alle offerte validate (SPEC §2.1, §3.2).

Gemella di `estrazione_scontrino`: immagine ridotta -> `Provider` (prompt + schema) -> lettura del
JSON -> validazione offerta per offerta (ADR 0018). Una pagina per richiesta, una sola chiamata,
nessun retry. Si ferma al JSON validato: niente `Flyer` né `Offer`. Nessuna redazione: una pagina
di volantino non contiene dati personali. Il modulo non importa nessun SDK.
"""

import asyncio
import json
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import cast

from pydantic import TypeAdapter, ValidationError

from spesometro_core.enumerazioni import CondizioneOfferta
from spesometro_core.errori_estrazione import (
    OutputNonValido,
    RifiutoDelModello,
    RispostaTroncata,
    Violazione,
)
from spesometro_core.provider.base import MotivoArresto, Provider, RispostaProvider
from spesometro_core.provider.listino import costo_usd
from spesometro_core.redazione import Json
from spesometro_core.riduzione_immagine import riduci_immagine
from spesometro_core.volantino import (
    OffertaVolantino,
    PaginaVolantino,
    json_schema_pagina_volantino,
)

# Etichetta che cambia a ogni modifica del prompt (SPEC §3.2): finisce nell'esito e nelle
# predizioni.
VERSIONE_PROMPT_PAGINA = "volantino-v2"

# Le frasi sono coperte da `eval/tests/test_prompt_volantino.py`, che le confronta con la sezione
# «Regole delle pagine di volantino» di `eval/COME_ANNOTARE.md`: cambiando una regola nella guida
# va cambiata anche qui.
PROMPT_PAGINA = """\
Leggi la pagina di un volantino di un supermercato italiano nell'immagine e restituisci le sue \
offerte nel formato JSON richiesto.

Regole:
- Leggi la pagina per intero: un'offerta per ogni prodotto in promozione.
- I campi non stampati restano `null` e non si calcolano mai: niente prezzo al kg ricavato, \
niente validità dedotta dalla copertina.
- `testo_grezzo` è il nome del prodotto come stampato (stessa grafia e maiuscole della pagina), \
senza la marca (va in `marca`), senza peso, formato o numero di pezzi (vanno nella confezione), \
senza prezzi e senza diciture promozionali («L'ETTO», «OFFERTA Family», «Sottocosto», «-28%», \
«Con Lidl Plus», «Pezzi: 85.392», «100% italiano»). Restano le parole che qualificano il prodotto \
(«senza lattosio», «grattugiato», «alta qualità», DOP, IGP).
- Non inventare offerte e non correggere i prezzi.
- La confezione va nell'unità base (kg, L o pezzo): 500 g diventa 0,5 kg.
- `prezzo_unitario` è quello stampato, con la sua unità in `unita`: nel campo va solo il numero, \
con il punto decimale e senza unità né «€» (4,90 €/kg diventa 4.90).
- Le offerte riservate ai titolari di carta o ai soci (Lidl Plus, Family, soci Coop) hanno \
condizione `carta_fedelta`.
- 3×2, «il secondo a metà prezzo» e simili hanno condizione `multi_acquisto` con \
`quantita_minima`; il prezzo unitario effettivo a quella quantità si legge solo se è stampato.
- `sconto_dichiarato` è la percentuale stampata (35 per «-35%»).
"""


class MotivoScarto(StrEnum):
    NON_VALIDA = "non_valida"  # fuori dai limiti dello schema dell'offerta
    PREZZI_INCOERENTI = "prezzi_incoerenti"  # ticket 02: il prezzo unitario non torna (ADR 0018)


@dataclass(frozen=True)
class OffertaScartata:
    """Un'offerta della pagina che non entra nel risultato, dichiarata col suo motivo.

    Nessun valore nella rappresentazione: solo il motivo e, per le non valide, nomi di campo e
    codici di validazione. Il testo grezzo (se si legge) resta accessibile ma fuori da `repr`.
    """

    motivo: MotivoScarto
    testo_grezzo: str | None = field(default=None, repr=False)
    violazioni: tuple[Violazione, ...] = ()


@dataclass(frozen=True)
class EsitoPagina:
    pagina: PaginaVolantino  # solo le offerte rimaste, nell'ordine del modello
    scartate: tuple[OffertaScartata, ...]
    modello: str
    versione_prompt: str
    costo_usd: Decimal
    tempo_s: float  # orologio, dall'ingresso all'esito
    motivo_arresto: MotivoArresto

    @property
    def scartate_per_motivo(self) -> dict[MotivoScarto, int]:
        """Conteggio delle scartate per motivo, solo i motivi con n > 0."""
        return dict(Counter(scartata.motivo for scartata in self.scartate))


async def estrai_pagina_volantino(provider: Provider, dati: bytes) -> EsitoPagina:
    """Una chiamata al `Provider` per una pagina (JPEG, PNG o WEBP); nessun retry.

    Un file che non è un'immagine dà `ErroreImmagine` prima della chiamata. Rifiuto, risposta
    troncata, JSON illeggibile o struttura sbagliata sono errori tipizzati; un'offerta che non
    passa è scartata e non fa perdere le altre. Gli errori dell'SDK salgono così come sono.
    """
    inizio = time.perf_counter()
    immagine = await asyncio.to_thread(riduci_immagine, dati)

    risposta = await provider.genera([immagine.jpeg], PROMPT_PAGINA, json_schema_pagina_volantino())

    costo = costo_usd(risposta.modello, risposta.token_ingresso, risposta.token_uscita)
    offerte_grezze = _offerte_grezze(risposta, costo)
    offerte, scartate = _valida_offerte(offerte_grezze)
    return EsitoPagina(
        pagina=PaginaVolantino(offerte=offerte),
        scartate=scartate,
        modello=risposta.modello,
        versione_prompt=VERSIONE_PROMPT_PAGINA,
        costo_usd=costo,
        tempo_s=time.perf_counter() - inizio,
        motivo_arresto=risposta.motivo_arresto,
    )


def _offerte_grezze(risposta: RispostaProvider, costo: Decimal) -> list[Json]:
    """Motivo di arresto prima del JSON, poi la lettura della struttura della pagina."""
    if risposta.motivo_arresto is MotivoArresto.RIFIUTO:
        raise RifiutoDelModello(
            json_grezzo=_oggetto_json(risposta.testo_json), costo_usd=costo, tentativi=1
        )
    if risposta.motivo_arresto is MotivoArresto.TRONCATA:
        raise RispostaTroncata(
            json_grezzo=_oggetto_json(risposta.testo_json), costo_usd=costo, tentativi=1
        )
    try:
        dati = cast(Json, json.loads(risposta.testo_json))
    except ValueError:
        raise _struttura_sbagliata("", "json_invalid", None, costo) from None
    if not isinstance(dati, dict):
        raise _struttura_sbagliata("", "model_type", None, costo)
    if "offerte" not in dati:
        raise _struttura_sbagliata("offerte", "missing", dati, costo)
    offerte = dati["offerte"]
    if not isinstance(offerte, list):
        raise _struttura_sbagliata("offerte", "list_type", dati, costo)
    return offerte


def _valida_offerte(
    offerte_grezze: list[Json],
) -> tuple[list[OffertaVolantino], tuple[OffertaScartata, ...]]:
    offerte: list[OffertaVolantino] = []
    scartate: list[OffertaScartata] = []
    for grezza in offerte_grezze:
        try:
            offerta = _OFFERTA.validate_python(grezza)
        except ValidationError as errore:
            # Niente `raise ... from`: la ValidationError porta i valori di ingresso.
            scartate.append(
                OffertaScartata(MotivoScarto.NON_VALIDA, _testo_grezzo(grezza), _violazioni(errore))
            )
            continue
        if not _prezzi_coerenti(offerta):
            # Nessun valore nello scarto: solo il motivo e il testo grezzo (fuori da `repr`).
            scartate.append(OffertaScartata(MotivoScarto.PREZZI_INCOERENTI, offerta.testo_grezzo))
            continue
        offerte.append(offerta)
    return offerte, tuple(scartate)


_OFFERTA = TypeAdapter(OffertaVolantino)

_TOLLERANZA_MINIMA = Decimal("0.02")  # euro
_TOLLERANZA_RELATIVA = Decimal("0.02")  # 2% del prezzo della confezione


def _prezzi_coerenti(offerta: OffertaVolantino) -> bool:
    """`prezzo_unitario × confezione_quantita` torna col prezzo della confezione (ADR 0018).

    Si controlla solo con prezzo unitario e confezione presenti e nella stessa unità, e mai per
    `multi_acquisto` (lì il prezzo unitario vale alla `quantita_minima`): negli altri casi passa.
    """
    if (
        offerta.prezzo_unitario is None
        or offerta.confezione_quantita is None
        or offerta.unita is None
        or offerta.confezione_unita is None
        or offerta.unita != offerta.confezione_unita
        or offerta.condizione is CondizioneOfferta.MULTI_ACQUISTO
    ):
        return True
    atteso = offerta.prezzo_unitario * offerta.confezione_quantita
    tolleranza = max(_TOLLERANZA_MINIMA, _TOLLERANZA_RELATIVA * offerta.prezzo_confezione)
    return abs(atteso - offerta.prezzo_confezione) <= tolleranza


def _testo_grezzo(grezza: Json) -> str | None:
    if isinstance(grezza, dict) and isinstance(grezza.get("testo_grezzo"), str):
        return cast(str, grezza["testo_grezzo"])
    return None


def _oggetto_json(testo: str) -> Mapping[str, Json] | None:
    """Il JSON di una risposta che non è un risultato, se si legge come oggetto; altrimenti None.
    Non si redige: una pagina di volantino non contiene dati personali."""
    try:
        dati = json.loads(testo)
    except ValueError:
        return None
    return cast(Mapping[str, Json], dati) if isinstance(dati, dict) else None


def _struttura_sbagliata(
    percorso: str, codice: str, grezzo: Mapping[str, Json] | None, costo: Decimal
) -> OutputNonValido:
    return OutputNonValido(
        (Violazione(percorso, codice),), json_grezzo=grezzo, costo_usd=costo, tentativi=1
    )


def _violazioni(errore: ValidationError) -> tuple[Violazione, ...]:
    return tuple(
        Violazione(".".join(str(parte) for parte in dettaglio["loc"]), dettaglio["type"])
        for dettaglio in errore.errors(
            include_url=False, include_context=False, include_input=False
        )
    )
