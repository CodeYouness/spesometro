"""Chiamate a blocchi: ordine, quante insieme, errori."""

import asyncio

import pytest
from spesometro_core.blocchi import per_blocchi


async def test_risultati_nell_ordine_dei_blocchi_e_mai_piu_di_insieme_alla_volta() -> None:
    in_corso = massimo = 0

    async def chiama(n: int) -> int:
        nonlocal in_corso, massimo
        in_corso += 1
        massimo = max(massimo, in_corso)
        await asyncio.sleep(0.001 * (6 - n))  # gli ultimi finiscono prima
        in_corso -= 1
        return n * 10

    assert await per_blocchi(range(6), chiama, insieme=2) == [0, 10, 20, 30, 40, 50]
    assert massimo == 2


async def test_al_primo_errore_gli_altri_si_annullano_e_l_errore_sale_com_e() -> None:
    annullati: list[int] = []

    async def chiama(n: int) -> int:
        if n == 0:
            await asyncio.sleep(0)
            raise ConnectionError("rete giù")
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            annullati.append(n)
            raise
        return n

    with pytest.raises(ConnectionError):
        await per_blocchi(range(3), chiama)
    assert annullati == [1, 2]


async def test_nessun_blocco_nessuna_chiamata() -> None:
    async def chiama(_: int) -> int:
        raise AssertionError("non va chiamata")

    assert await per_blocchi([], chiama) == []


async def test_annullato_da_fuori_annulla_i_blocchi_in_corso() -> None:
    annullati: list[int] = []

    async def chiama(n: int) -> int:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            annullati.append(n)
            raise
        return n

    compito = asyncio.create_task(per_blocchi(range(2), chiama))
    await asyncio.sleep(0.01)
    compito.cancel()
    with pytest.raises(asyncio.CancelledError):
        await compito
    assert annullati == [0, 1]
