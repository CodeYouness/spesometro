"""Il ricontrollo delle sessioni (S5-16): memoria di un minuto, guasto, limite, voci."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from spesometro_db.sessioni import SessioneAperta
from spesometro_web import controllo_sessioni
from spesometro_web.archivio_sessioni import Guasto
from spesometro_web.controllo_sessioni import (
    LIMITE_SENZA_CONTROLLO,
    VALIDITA_ESITO,
    VALIDITA_GUASTO,
    ControlloSessioni,
    StatoSessione,
)

INIZIO = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
SECONDO = timedelta(seconds=1)
APERTA = SessioneAperta(uuid.uuid4(), "a@b.it", INIZIO)


class Archivio:
    def __init__(self) -> None:
        self.aperte = {"s": APERTA}
        self.guasto = False
        self.letture = 0
        self.via_libera: asyncio.Event | None = None

    async def salva(self, id_sessione: str, aperta: SessioneAperta) -> bool:
        self.aperte[id_sessione] = aperta
        return not self.guasto

    async def leggi(self, id_sessione: str) -> SessioneAperta | Guasto | None:
        self.letture += 1
        letta = self.aperte.get(id_sessione)
        if self.via_libera is not None:
            await self.via_libera.wait()
        return Guasto() if self.guasto else letta

    async def elimina(self, id_sessione: str) -> bool:
        self.aperte.pop(id_sessione, None)
        return not self.guasto


class Prova:
    def __init__(self) -> None:
        self.adesso = INIZIO
        self.archivio = Archivio()
        self.controllo = ControlloSessioni(self.archivio, lambda: self.adesso)


@pytest.fixture
def prova() -> Prova:
    return Prova()


async def test_l_esito_vale_un_minuto(prova: Prova) -> None:
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA
    prova.archivio.aperte.clear()

    prova.adesso += VALIDITA_ESITO - SECONDO
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA
    assert prova.archivio.letture == 1

    prova.adesso += SECONDO
    assert await prova.controllo.stato("s") is StatoSessione.CHIUSA


async def test_un_guasto_non_chiude_e_si_riprova_dopo_mezzo_minuto(prova: Prova) -> None:
    prova.archivio.guasto = True
    assert await prova.controllo.stato("s") is StatoSessione.NON_VERIFICATA

    prova.adesso += VALIDITA_GUASTO - SECONDO
    assert await prova.controllo.stato("s") is StatoSessione.NON_VERIFICATA
    assert prova.archivio.letture == 1

    prova.adesso += SECONDO
    prova.archivio.guasto = False
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA


async def _giri(prova: Prova, fino_a: timedelta, id_sessione: str = "s") -> StatoSessione:
    stato = await prova.controllo.stato(id_sessione)
    while prova.adesso < INIZIO + fino_a:
        prova.adesso += timedelta(minutes=1)
        stato = await prova.controllo.stato(id_sessione)
    return stato


async def test_mezz_ora_senza_un_controllo_riuscito_e_non_disponibile(prova: Prova) -> None:
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA
    prova.archivio.guasto = True

    un_minuto_prima = LIMITE_SENZA_CONTROLLO - timedelta(minutes=1)
    assert await _giri(prova, un_minuto_prima) is StatoSessione.NON_VERIFICATA
    assert await _giri(prova, LIMITE_SENZA_CONTROLLO) is StatoSessione.NON_DISPONIBILE

    prova.archivio.guasto = False
    prova.adesso += VALIDITA_GUASTO
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA


async def test_chi_torna_durante_un_guasto_non_ricomincia_la_mezz_ora(prova: Prova) -> None:
    prova.archivio.guasto = True
    await _giri(prova, LIMITE_SENZA_CONTROLLO)

    assert await prova.controllo.stato("mai-vista") is StatoSessione.NON_DISPONIBILE


async def test_chi_torna_dopo_ore_e_trova_un_guasto_appena_nato_non_e_respinto(
    prova: Prova,
) -> None:
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA
    prova.adesso += LIMITE_SENZA_CONTROLLO * 3
    prova.archivio.guasto = True

    assert await prova.controllo.stato("s") is StatoSessione.NON_VERIFICATA


async def test_dopo_l_uscita_non_si_ripristina(prova: Prova) -> None:
    assert await prova.controllo.ripristina("s") == APERTA
    assert await prova.controllo.elimina("s")

    assert await prova.controllo.ripristina("s") is None


async def test_il_ripristino_rilegge_sempre_un_si(prova: Prova) -> None:
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA
    prova.archivio.aperte.clear()

    assert await prova.controllo.ripristina("s") is None


async def test_una_lettura_partita_prima_dell_uscita_non_vale(prova: Prova) -> None:
    prova.archivio.via_libera = asyncio.Event()
    lettura = asyncio.create_task(prova.controllo.stato("s"))
    await asyncio.sleep(0)
    assert await prova.controllo.elimina("s")
    prova.archivio.via_libera.set()

    assert await lettura is StatoSessione.CHIUSA
    assert await prova.controllo.stato("s") is StatoSessione.CHIUSA


async def test_un_nuovo_login_vale_subito(prova: Prova) -> None:
    await prova.controllo.elimina("s")
    assert await prova.controllo.stato("s") is StatoSessione.CHIUSA

    assert await prova.controllo.salva("s", APERTA)
    assert await prova.controllo.stato("s") is StatoSessione.VALIDA


async def test_le_voci_vecchie_escono_e_c_e_un_massimo(
    prova: Prova, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(controllo_sessioni, "MASSIMO_VOCI", 3)
    for i in range(10):
        await prova.controllo.ripristina(f"senza-riga-{i}")
    assert len(prova.controllo._voci) == 3

    prova.adesso += LIMITE_SENZA_CONTROLLO
    await prova.controllo.stato("s")
    assert len(prova.controllo._voci) == 1
