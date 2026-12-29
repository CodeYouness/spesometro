"""Catalogo comune (ADR 0039): consegna, ripetizione, eliminazione, ritiro."""

import uuid
from datetime import timedelta

from spesometro_core import Catena
from spesometro_db.catalogo_comune import consegna, da_consegnare, ritira, ritira_catena
from spesometro_db.volantini import TIPO_MATCHING_VOLANTINO, elimina_volantino

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente
from packages.db.tests.integration.test_volantini import TESTATA, volantino_confermato
from packages.db.tests.integration.test_volantini_riuso import (  # noqa: F401
    IMPRONTA,
    _job,
    _offerte,
    _righe,
    donatore_letto,
    fabbrica,
)

OGGI = TESTATA.validita_a


async def passata(
    fabbrica: Fabbrica,  # noqa: F811
    catalogo: uuid.UUID,
    *,
    esclusi: tuple[uuid.UUID, ...] = (),
    oggi=OGGI,
) -> int:
    voci = await da_consegnare(fabbrica, catalogo_user_id=catalogo, esclusi=esclusi, oggi=oggi)
    return sum([await consegna(fabbrica, catalogo_user_id=catalogo, voce=v) for v in voci])


async def _flyer(fabbrica: Fabbrica, user_id: uuid.UUID):  # noqa: F811
    return await _righe(fabbrica, "SELECT * FROM flyer WHERE user_id = :u", u=user_id)


async def test_consegna_una_volta_sola_con_offerte_e_abbinamento(
    fabbrica: Fabbrica,  # noqa: F811
) -> None:
    catalogo, io, demo = [await utente(fabbrica) for _ in range(3)]
    await donatore_letto(fabbrica, catalogo)

    assert await passata(fabbrica, catalogo, esclusi=(demo,)) == 1
    assert await passata(fabbrica, catalogo, esclusi=(demo,)) == 0

    [mio] = await _flyer(fabbrica, io)
    [suo] = await _flyer(fabbrica, catalogo)
    assert mio["id"] != suo["id"]
    assert (mio["catena"], mio["sha256"]) == (suo["catena"], suo["sha256"])
    assert mio["validita_a"] == suo["validita_a"]
    assert len(await _offerte(fabbrica, io)) == 3
    [abbinamento] = await _job(fabbrica, io, TIPO_MATCHING_VOLANTINO)
    assert abbinamento["payload"]["catalogo"] is True
    assert await _flyer(fabbrica, demo) == []


async def test_un_volantino_eliminato_non_rinasce_nemmeno_se_ricaricato(
    fabbrica: Fabbrica,  # noqa: F811
) -> None:
    catalogo, io = await utente(fabbrica), await utente(fabbrica)
    originale = await donatore_letto(fabbrica, catalogo)
    await passata(fabbrica, catalogo)
    [mio] = await _flyer(fabbrica, io)
    await elimina_volantino(fabbrica, user_id=io, flyer_id=mio["id"])
    assert await passata(fabbrica, catalogo) == 0
    await elimina_volantino(fabbrica, user_id=catalogo, flyer_id=originale)
    await donatore_letto(fabbrica, catalogo)
    assert await passata(fabbrica, catalogo) == 0
    assert await _flyer(fabbrica, io) == []


async def test_scaduti_e_incompleti_non_si_consegnano(
    fabbrica: Fabbrica,  # noqa: F811
) -> None:
    catalogo, io = await utente(fabbrica), await utente(fabbrica)
    await volantino_confermato(fabbrica, catalogo, pagine=2, impronta="in-corso")
    assert await passata(fabbrica, catalogo) == 0
    await donatore_letto(fabbrica, catalogo)
    assert await passata(fabbrica, catalogo, oggi=OGGI + timedelta(days=1)) == 0
    assert await _flyer(fabbrica, io) == []


async def test_il_ritiro_toglie_le_copie_ma_non_i_file_caricati_dall_utente(
    fabbrica: Fabbrica,  # noqa: F811
) -> None:
    catalogo, io, proprio = [await utente(fabbrica) for _ in range(3)]
    await donatore_letto(fabbrica, catalogo)
    # Lo stesso file caricato da un altro: offerte copiate alla conferma (ADR 0036), ma suo.
    await volantino_confermato(fabbrica, proprio, impronta=IMPRONTA)
    assert await passata(fabbrica, catalogo) == 1

    assert await ritira(fabbrica, catalogo_user_id=catalogo, sha256=IMPRONTA) == 1

    assert await _flyer(fabbrica, io) == [] == await _flyer(fabbrica, catalogo)
    assert len(await _flyer(fabbrica, proprio)) == 1
    assert len(await _offerte(fabbrica, proprio)) == 3
    assert await passata(fabbrica, catalogo) == 0


async def test_il_ritiro_di_una_catena_toglie_anche_le_copie_orfane(
    fabbrica: Fabbrica,  # noqa: F811
) -> None:
    catalogo, io = await utente(fabbrica), await utente(fabbrica)
    originale = await donatore_letto(fabbrica, catalogo)
    await passata(fabbrica, catalogo)
    await elimina_volantino(fabbrica, user_id=catalogo, flyer_id=originale)
    altra = next(c for c in Catena if c is not TESTATA.catena)

    assert await ritira_catena(fabbrica, catalogo_user_id=catalogo, catena=altra) == 0
    assert await ritira_catena(fabbrica, catalogo_user_id=catalogo, catena=TESTATA.catena) == 1
    assert await _flyer(fabbrica, io) == []
