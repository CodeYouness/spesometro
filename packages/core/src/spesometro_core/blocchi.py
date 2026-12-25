"""Chiamate al modello a blocchi, qualcuna alla volta: le usano i due matching (righe degli
scontrini e offerte). Un `Job` ha un lease di 5 minuti, che blocchi in sequenza supererebbero."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence

BLOCCHI_INSIEME = 4


async def per_blocchi[B, R](
    blocchi: Sequence[B], chiama: Callable[[B], Awaitable[R]], *, insieme: int = BLOCCHI_INSIEME
) -> list[R]:
    """`chiama` su ogni blocco, al massimo `insieme` alla volta; risultati nell'ordine dei
    blocchi. Al primo errore gli altri si annullano e l'errore sale così com'è (non in un
    `ExceptionGroup`): la politica degli errori del `Job` guarda il suo tipo. Con più
    errori insieme sale il primo in ordine di tempo."""
    posti = asyncio.Semaphore(insieme)

    async def una(blocco: B) -> R:
        async with posti:
            return await chiama(blocco)

    compiti = [asyncio.ensure_future(una(b)) for b in blocchi]
    try:
        return await asyncio.gather(*compiti)
    finally:
        for compito in compiti:
            compito.cancel()
        await asyncio.gather(*compiti, return_exceptions=True)
