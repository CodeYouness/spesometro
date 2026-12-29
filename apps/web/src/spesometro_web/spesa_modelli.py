"""I modelli del worker che contano la propria spesa (S5-12, ADR 0030).

Un `Job` fa più chiamate: se una cade per la rete, quelle riuscite sono pagate lo stesso, ma
l'eccezione non porta il loro costo. `crea_worker` avvolge qui i suoi modelli: ogni risposta segna
la sua spesa nell'esecuzione del `Job` in corso (`segna_spesa`) e la coda la scrive nel
`risultato`, comunque il tentativo finisca. Esecutori e regole dei modelli non cambiano.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from spesometro_core.provider.base import Provider, RispostaProvider, Turno
from spesometro_core.provider.chat import Incorporamento, Incorporatore
from spesometro_core.provider.listino import ModelloSenzaListino, costo_usd
from spesometro_db.coda import segna_spesa


def _segna(modello: str, token_ingresso: int, token_uscita: int) -> None:
    try:
        costo = costo_usd(modello, token_ingresso, token_uscita)
    except ModelloSenzaListino:
        return  # lo solleva chi calcola il costo dell'esito: qui non si nasconde la risposta
    segna_spesa(costo)


class ProviderContato:
    def __init__(self, provider: Provider) -> None:
        self._provider = provider
        self.modello = provider.modello

    async def genera(
        self,
        immagini: Sequence[bytes],
        prompt: str,
        schema: Mapping[str, Any],
        turni_precedenti: Sequence[Turno] = (),
    ) -> RispostaProvider:
        risposta = await self._provider.genera(immagini, prompt, schema, turni_precedenti)
        _segna(risposta.modello, risposta.token_ingresso, risposta.token_uscita)
        return risposta


class IncorporatoreContato:
    def __init__(self, incorporatore: Incorporatore) -> None:
        self._incorporatore = incorporatore
        self.modello_embedding = incorporatore.modello_embedding

    async def incorpora(self, testi: Sequence[str]) -> Incorporamento:
        esito = await self._incorporatore.incorpora(testi)
        _segna(esito.modello, esito.token, 0)
        return esito
