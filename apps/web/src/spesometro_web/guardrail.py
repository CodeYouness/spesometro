"""Controllo dei guardrail agli ingressi che accodano lavoro per i modelli (ADR 0030).

Ogni azione dell'utente che fa partire un modello passa di qui prima di caricare file o accodare:
caricamento di scontrini e volantini, conferma di una bozza e di un volantino, «Riprova» del
matching, «È un prodotto», «Riprova le pagine fallite» e «Riabbina le offerte». Si legge il
consumo dai `Job` (`spesometro_db.guardrail`) e si applicano le regole di
`spesometro_core.guardrail`. I `Job` accodati da altri `Job` non passano di qui, salvo la riprova
delle offerte (`controllo_spesa`).

Controllo e accodamento non sono atomici: due azioni nello stesso istante possono superare un
limite di un'unità (accettato, 1 worker e pochi utenti).
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime

from spesometro_core.guardrail import (
    FUORI_QUOTA,
    LIMITI_DEFAULT,
    Limiti,
    Richiesta,
    Rifiutato,
    ammissione,
)
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.guardrail import ControlloSpesa, consumo, segnala_rifiuto
from sqlalchemy.ext.asyncio import AsyncSession

from spesometro_web.demo import e_account_demo

# «Riprova», «Riabbina» e «È un prodotto»: tetti di spesa sì, quote no (rifiniture 02).
SENZA_QUOTA = FUORI_QUOTA

_limiti = LIMITI_DEFAULT
_catalogo_user_id: uuid.UUID | None = None


def imposta_limiti(limiti: Limiti, *, catalogo_user_id: uuid.UUID | None = None) -> None:
    """Lo chiama `mount_ui` una volta all'avvio, coi valori delle variabili d'ambiente: un punto
    solo, che ogni ingresso legge con `limiti_di`. `catalogo_user_id`: l'account del catalogo
    comune (ADR 0039), che ha la sua quota di pagine."""
    global _limiti, _catalogo_user_id
    _limiti = limiti
    _catalogo_user_id = catalogo_user_id


def limiti_di(user_id: uuid.UUID) -> Limiti:
    if user_id == _catalogo_user_id:
        return replace(_limiti, pagine_giorno=_limiti.pagine_catalogo)
    return _limiti


def controllo_spesa(user_id: uuid.UUID, adesso: datetime) -> ControlloSpesa:
    """I tetti per le funzioni di `spesometro_db` che accodano da sé la riprova delle offerte."""
    return ControlloSpesa(limiti_di(user_id), adesso)


async def verifica_in_sessione(
    session: AsyncSession, *, user_id: uuid.UUID, richiesta: Richiesta, adesso: datetime
) -> Rifiutato | None:
    """`None` se l'azione è ammessa, altrimenti il rifiuto (già segnalato nel log se per
    spesa). Nella sessione di chi chiama, per chi controlla dentro la sua transazione."""
    letto = await consumo(session, user_id=user_id, adesso=adesso)
    esito = ammissione(letto, richiesta, demo=e_account_demo(user_id), limiti=limiti_di(user_id))
    if isinstance(esito, Rifiutato):
        segnala_rifiuto(esito, user_id=user_id, adesso=adesso)
        return esito
    return None


def lettura_lavori_di_oggi(
    session_factory: FabbricaSessioni, orologio: Callable[[], datetime]
) -> Callable[[uuid.UUID], Awaitable[int]]:
    """I lavori della quota demo (`TIPI_JOB_QUOTA`) dell'utente oggi: per la fascia demo."""

    async def leggi(user_id: uuid.UUID) -> int:
        async with session_factory() as session:
            return (await consumo(session, user_id=user_id, adesso=orologio())).job_quota_oggi

    return leggi


async def verifica_ammissione(
    session_factory: FabbricaSessioni,
    *,
    user_id: uuid.UUID,
    richiesta: Richiesta,
    adesso: datetime,
) -> Rifiutato | None:
    """Come `verifica_in_sessione`, in una sessione sua."""
    async with session_factory() as session:
        return await verifica_in_sessione(
            session, user_id=user_id, richiesta=richiesta, adesso=adesso
        )
