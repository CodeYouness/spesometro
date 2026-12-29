"""La riduzione delle immagini non gira mai nel ciclo degli eventi (S5-13): web, coda e ricalcolo
stanno in un solo processo, e una foto pesante fermerebbe tutti."""

import threading
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from spesometro_core import (
    estrazione_pagina_volantino,
    estrazione_scontrino,
    testata_volantino,
)
from spesometro_core.provider.finto import ProviderFinto


class _Fermata(Exception):
    """La riduzione finta si ferma qui: del resto della funzione non importa."""


@pytest.mark.parametrize(
    ("modulo", "riduzione", "funzione"),
    [
        (estrazione_scontrino, "fette_scontrino", estrazione_scontrino.estrai_scontrino),
        (
            estrazione_pagina_volantino,
            "riduci_immagine",
            estrazione_pagina_volantino.estrai_pagina_volantino,
        ),
        (testata_volantino, "riduci_immagine", testata_volantino.proponi_testata),
    ],
    ids=["scontrino", "pagina", "testata"],
)
async def test_la_riduzione_gira_in_un_altro_thread(
    monkeypatch: pytest.MonkeyPatch,
    modulo: Any,
    riduzione: str,
    funzione: Callable[..., Awaitable[object]],
) -> None:
    thread: list[int] = []

    def finta(dati: bytes) -> None:
        thread.append(threading.get_ident())
        raise _Fermata

    monkeypatch.setattr(modulo, riduzione, finta)

    with pytest.raises(_Fermata):
        await funzione(ProviderFinto([]), b"")

    [usato] = thread
    assert usato != threading.get_ident()
