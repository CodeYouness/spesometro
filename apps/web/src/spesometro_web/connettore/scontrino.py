"""`registra_scontrino`: la bozza letta dal modello dell'utente (ADR 0038).

Il JSON fa la stessa strada di un'estrazione nostra: redazione, schema `Scontrino`, somma delle
righe. Il risultato è un `Job` di estrazione già `done` con la bozza `da_confermare`, senza
originale nello Storage: la conferma resta all'utente, nella pagina del `Job`.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from pydantic import ValidationError
from spesometro_core import StatoJob
from spesometro_core.errori_estrazione import violazioni_di
from spesometro_core.estrazione_scontrino import EsitoEstrazione, messaggio_discrepanza
from spesometro_core.guardrail import Rifiutato, messaggio_rifiuto
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.redazione import Json, redigi
from spesometro_core.scontrino import Scontrino, discrepanza_somma_totale
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.models import Job, Receipt
from sqlalchemy import func, insert, select

from spesometro_web.guardrail import CARICAMENTO, verifica_in_sessione
from spesometro_web.salvataggio.caricamento import CHIAVE_IMPRONTA
from spesometro_web.salvataggio.esecuzione import (
    TIPO_ESTRAZIONE,
    chiave_naturale,
    risultato_estrazione,
)
from spesometro_web.salvataggio.letture import condizione_bozza_aperta

VERSIONE_LETTURA = "mcp-v1"
RIGHE_MASSIME_SCONTRINO = 300
LUNGHEZZA_TESTO = 200


@dataclass(frozen=True, slots=True)
class BozzaCreata:
    job_id: uuid.UUID
    discrepanza: Decimal
    gia_aperta: bool = False


@dataclass(frozen=True, slots=True)
class NonRegistrato:
    """Perché la bozza non c'è, in parole per il modello dell'utente."""

    motivo: str


def _valida(dati: dict[str, Any]) -> tuple[Scontrino, dict[str, Json]] | NonRegistrato:
    redatto = redigi(cast(Json, dati)).dati
    try:
        scontrino = Scontrino.model_validate(redatto)
    except ValidationError as errore:
        # Solo campi e codici: i valori non tornano indietro né vanno nei log.
        campi = "; ".join(f"{v.percorso or 'scontrino'}: {v.codice}" for v in violazioni_di(errore))
        return NonRegistrato(f"dati non validi ({campi})")
    if not scontrino.righe:
        return NonRegistrato("lo scontrino non ha righe")
    testi = [r.testo_grezzo for r in scontrino.righe]
    testi += [s.descrizione for s in scontrino.sconti_scontrino]
    if len(testi) > RIGHE_MASSIME_SCONTRINO or any(len(t) > LUNGHEZZA_TESTO for t in testi):
        return NonRegistrato(
            f"al massimo {RIGHE_MASSIME_SCONTRINO} righe da {LUNGHEZZA_TESTO} caratteri"
        )
    return scontrino, cast(dict[str, Json], redatto)


def impronta_dello_scontrino(scontrino: Scontrino) -> str:
    """sha256 della forma canonica: lo stesso scontrino inviato due volte ha la stessa impronta."""
    canonico = json.dumps(scontrino.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(b"mcp:" + canonico.encode()).hexdigest()


async def registra_scontrino(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    dati: dict[str, Any],
    accetta_differenza: bool,
    nome_client: str,
    adesso: datetime,
) -> BozzaCreata | NonRegistrato:
    valido = _valida(dati)
    if isinstance(valido, NonRegistrato):
        return valido
    scontrino, grezzo = valido
    discrepanza = discrepanza_somma_totale(scontrino)
    if discrepanza != 0 and not accetta_differenza:
        return NonRegistrato(
            f"{messaggio_discrepanza(scontrino, discrepanza)}. Ricontrolla la foto; se hai letto "
            "tutto bene richiama con accetta_differenza=true"
        )
    impronta = impronta_dello_scontrino(scontrino)
    esito = EsitoEstrazione(
        scontrino=scontrino,
        estrazione_grezza=grezzo,
        modello=f"mcp:{nome_client}",
        versione_prompt=VERSIONE_LETTURA,
        discrepanza=discrepanza,
        tentativi=1,
        conteggi_redazione={},
        costo_usd=Decimal(0),
        tempo_s=0.0,
        motivo_arresto=MotivoArresto.COMPLETA,
    )
    async with session_factory() as session, session.begin():
        # Due invii insieme dello stesso utente: uno alla volta, così la bozza resta una.
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"mcp:{user_id}", 0)))
        )
        aperta = await session.scalar(
            select(Job.id)
            .where(
                condizione_bozza_aperta(),
                Job.user_id == user_id,
                Job.payload[CHIAVE_IMPRONTA].astext == impronta,
            )
            .limit(1)
        )
        if aperta is not None:
            return BozzaCreata(aperta, discrepanza, gia_aperta=True)
        chiave = chiave_naturale(scontrino)
        if chiave is not None:
            salvato = await session.scalar(
                select(Receipt.id).where(
                    Receipt.user_id == user_id,
                    Receipt.catena == chiave.catena,
                    Receipt.data_ora == chiave.data_ora,
                    Receipt.totale == chiave.totale,
                )
            )
            if salvato is not None:
                return NonRegistrato("questo scontrino è già salvato")
        rifiuto = await verifica_in_sessione(
            session, user_id=user_id, richiesta=CARICAMENTO, adesso=adesso
        )
        if isinstance(rifiuto, Rifiutato):
            return NonRegistrato(messaggio_rifiuto(rifiuto))
        job_id = uuid.uuid4()
        await session.execute(
            insert(Job).values(
                id=job_id,
                user_id=user_id,
                tipo=TIPO_ESTRAZIONE,
                stato=StatoJob.DONE.value,
                tentativi=1,
                payload={CHIAVE_IMPRONTA: impronta},
                risultato=risultato_estrazione(esito),
            )
        )
    return BozzaCreata(job_id, discrepanza)
