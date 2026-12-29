"""Il ricontrollo delle sessioni aperte (S5-16, ADR 0042).

Middleware e timer di pagina chiedono qui se una sessione vale ancora. La lettura è una sola,
`ArchivioSessioni.leggi`: la stessa che ricrea la sessione dopo un deploy. L'esito resta in
memoria un minuto, quello di un guasto mezzo, con l'impronta della sessione come chiave.

Un guasto del database non chiude nessuna sessione. Dopo `LIMITE_SENZA_CONTROLLO` senza un
controllo riuscito l'app risponde «servizio non disponibile», e la sessione resta dov'è.
"""

from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, auto
from typing import Any

from spesometro_db.sessioni import SessioneAperta, impronta

from spesometro_web.archivio_sessioni import ArchivioSessioni, Guasto
from spesometro_web.orologio import Orologio
from spesometro_web.schede import chiudi_schede

VALIDITA_ESITO = timedelta(seconds=60)
VALIDITA_GUASTO = timedelta(seconds=30)
LIMITE_SENZA_CONTROLLO = timedelta(minutes=30)
MASSIMO_VOCI = 2000


class StatoSessione(Enum):
    VALIDA = auto()
    CHIUSA = auto()
    NON_VERIFICATA = auto()  # database giù da poco: si continua
    NON_DISPONIBILE = auto()  # database giù da troppo


@dataclass(frozen=True, slots=True)
class _Voce:
    esito: SessioneAperta | Guasto | None
    letto_il: datetime
    riuscito_il: datetime  # l'ultimo controllo riuscito, o l'inizio del guasto se non si conosce

    def fresca(self, adesso: datetime) -> bool:
        durata = VALIDITA_GUASTO if isinstance(self.esito, Guasto) else VALIDITA_ESITO
        # Un orologio tornato indietro non tiene buona una lettura del futuro.
        return timedelta(0) <= adesso - self.letto_il < durata

    def da_tenere(self, adesso: datetime) -> bool:
        """Oltre la validità di un esito serve ancora `riuscito_il`, se il database cade."""
        durata = VALIDITA_ESITO if self.esito is None else LIMITE_SENZA_CONTROLLO
        return adesso - self.letto_il < durata


class ControlloSessioni:
    def __init__(self, archivio: ArchivioSessioni, orologio: Orologio) -> None:
        self._archivio = archivio
        self._orologio = orologio
        self._voci: dict[str, _Voce] = {}
        self._guasto_dal: datetime | None = None

    async def salva(self, id_sessione: str, aperta: SessioneAperta) -> bool:
        """Il login: `False` se il database non ha scritto, e allora non si entra."""
        riuscito = await self._archivio.salva(id_sessione, aperta)
        if riuscito:
            self._segna(impronta(id_sessione), aperta)
        return riuscito

    async def elimina(self, id_sessione: str) -> bool:
        riuscito = await self._archivio.elimina(id_sessione)
        if riuscito:
            self._segna(impronta(id_sessione), None)
        return riuscito

    async def ripristina(self, id_sessione: str) -> SessioneAperta | None:
        """La sessione da ricreare quando lo storage è vuoto. Un «no» recente vale ancora; un
        «sì» si rilegge sempre, perché qui la sessione si riapre."""
        voce = self._voci.get(impronta(id_sessione))
        if (
            voce is None
            or isinstance(voce.esito, SessioneAperta)
            or not voce.fresca(self._orologio())
        ):
            voce = await self._rileggi(id_sessione)
        return voce.esito if isinstance(voce.esito, SessioneAperta) else None

    async def stato(self, id_sessione: str) -> StatoSessione:
        """Se una sessione in uso vale ancora: la riga c'è, il conto non è bloccato, il login è
        entro la durata."""
        voce = self._voci.get(impronta(id_sessione))
        if voce is None or not voce.fresca(self._orologio()):
            voce = await self._rileggi(id_sessione)
        if voce.esito is None:
            return StatoSessione.CHIUSA
        if isinstance(voce.esito, SessioneAperta):
            return StatoSessione.VALIDA
        if self._orologio() - voce.riuscito_il >= LIMITE_SENZA_CONTROLLO:
            return StatoSessione.NON_DISPONIBILE
        return StatoSessione.NON_VERIFICATA

    async def chiudi(self, id_sessione: str, sessione: MutableMapping[str, Any]) -> None:
        """Una sessione che non vale più: storage, riga e schede aperte."""
        sessione.clear()
        await self.elimina(id_sessione)
        chiudi_schede(id_sessione)

    async def _rileggi(self, id_sessione: str) -> _Voce:
        chiave = impronta(id_sessione)
        prima, adesso = self._voci.get(chiave), self._orologio()
        esito = await self._archivio.leggi(id_sessione)
        intanto = self._voci.get(chiave)
        if intanto is not None and intanto is not prima:
            return intanto  # un login, un'uscita o un'altra lettura durante l'attesa
        return self._segna(chiave, esito, adesso)

    def _segna(
        self, chiave: str, esito: SessioneAperta | Guasto | None, letto_il: datetime | None = None
    ) -> _Voce:
        adesso = letto_il or self._orologio()
        prima = self._voci.pop(chiave, None)
        if isinstance(esito, Guasto):
            self._guasto_dal = self._guasto_dal or adesso
            # Mai prima dell'inizio del guasto: chi torna dopo ore non paga il tempo in cui
            # non c'era.
            riuscito_il = (
                self._guasto_dal
                if prima is None
                else max(prima.riuscito_il, self._guasto_dal - VALIDITA_ESITO)
            )
        else:
            self._guasto_dal = None
            riuscito_il = adesso
        for vecchia in [k for k, v in self._voci.items() if not v.da_tenere(adesso)]:
            del self._voci[vecchia]
        while len(self._voci) >= MASSIMO_VOCI:
            del self._voci[next(iter(self._voci))]  # la meno recente: ogni scrittura va in fondo
        voce = self._voci[chiave] = _Voce(esito, adesso, riuscito_il)
        return voce
