"""Conferma della bozza: nasce il `Receipt` (ticket 06).

Postgres usa e getta, Storage finto, `ProviderFinto` con la risposta del JSON sintetico:
caricamento → passo del worker → conferma. Si guarda ciò che c'è nel database e nello Storage.
"""

import asyncio
import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from nicegui.testing import User
from spesometro_core.estrazione_scontrino import VERSIONE_PROMPT
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.models import Receipt
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino, impronta
from spesometro_web.salvataggio.conferma import (
    Bloccata,
    Confermata,
    NonConfermabile,
    conferma_bozza,
)
from spesometro_web.salvataggio.letture import job_di_estrazione
from spesometro_web.salvataggio.vista_bozza import scontrino_della_bozza
from spesometro_web.storage import ErroreStorage, StorageFinto
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ALTRO = uuid.UUID("66666666-7777-8888-9999-000000000000")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
PREFISSO_JOB = "/scontrini/job/"
ATTESA = 20  # tentativi da 0,1 s: la conferma scrive sul database

type Fabbrica = async_sessionmaker[AsyncSession]


def _json(nome: str) -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


async def _bozza(fabbrica: Fabbrica, storage: StorageFinto, *risposte: dict[str, Any]) -> uuid.UUID:
    """Un `Job` caricato ed estratto dal worker: una bozza `da_confermare` di `UID`."""
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "con_sconto.png").read_bytes(),
        content_type="image/png",
    )
    provider = ProviderFinto([risposta_finta(r) for r in risposte])
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )
    assert await worker.passo() is True
    return job_id


async def _conferma(
    fabbrica: Fabbrica, storage: StorageFinto, job_id: uuid.UUID, *, user_id: uuid.UUID = UID
) -> object:
    """Conferma la bozza così com'è estratta, come fa la pagina."""
    job = await job_di_estrazione(fabbrica, user_id=UID, job_id=job_id)
    assert job is not None
    scontrino = scontrino_della_bozza(job.risultato or {})
    return await conferma_bozza(
        fabbrica, storage, user_id=user_id, job_id=job_id, scontrino=scontrino, adesso=ADESSO
    )


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def test_la_conferma_salva_receipt_e_righe_a_nome_dell_utente(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    (receipt,) = await _righe(fabbrica, "SELECT * FROM receipt")
    assert receipt["id"] == esito.receipt_id
    assert receipt["user_id"] == UID
    assert receipt["catena"] == "lidl"
    assert receipt["data_ora"] == datetime(2026, 11, 2, 9, 12)
    assert receipt["totale"] == Decimal("10.09")
    assert receipt["impronta"] == impronta((SINTETICI / "con_sconto.png").read_bytes())
    assert receipt["sconti_scontrino"] == [
        {"descrizione": "BUONO SCONTO ESEMPIO", "importo": "0.50"}
    ]
    grezza = receipt["estrazione_grezza"]
    assert grezza["json"] == _json("con_sconto.json")
    assert grezza["modello"] == "claude-haiku-5-5"
    assert grezza["versione_prompt"] == VERSIONE_PROMPT
    assert grezza["tentativi"] == 1

    righe = await _righe(
        fabbrica, "SELECT * FROM receipt_line WHERE receipt_id = :id", id=esito.receipt_id
    )
    assert len(righe) == 5
    assert {r["user_id"] for r in righe} == {UID}


async def test_le_righe_hanno_provenienza_scontrino_auto_e_nessun_prodotto(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    righe = await _righe(fabbrica, "SELECT * FROM receipt_line ORDER BY testo_grezzo")
    assert len(righe) == 5
    for riga in righe:
        assert riga["fonte"] == "scontrino"
        assert riga["fonte_id"] == esito.receipt_id
        assert riga["stato"] == "auto"
        assert riga["product_id"] is None
    banane = next(r for r in righe if r["testo_grezzo"] == "BANANE")
    assert (banane["quantita"], banane["prezzo"], banane["sconto"]) == (
        Decimal("1.250"),
        Decimal("2.31"),
        Decimal("0.31"),
    )


async def test_una_riga_a_prezzo_negativo_si_salva_con_il_suo_prezzo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    await _conferma(fabbrica, storage, job_id)

    (vuoto,) = await _righe(
        fabbrica, "SELECT prezzo FROM receipt_line WHERE testo_grezzo = 'VUOTO A RENDERE'"
    )
    assert vuoto["prezzo"] == Decimal("-0.50")


async def test_il_job_e_confermato_con_l_id_del_receipt_e_l_originale_sparisce(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    assert f"{UID}/{job_id}" in storage.oggetti

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    (job,) = await _righe(fabbrica, "SELECT stato, risultato FROM job WHERE id = :id", id=job_id)
    assert job["stato"] == "done"
    assert job["risultato"]["esito"] == "confermata"
    assert job["risultato"]["receipt_id"] == str(esito.receipt_id)
    # Il costo resta nel `Job`.
    assert Decimal(job["risultato"]["costo_usd"]) > 0
    assert f"{UID}/{job_id}" not in storage.oggetti


class StorageCheNonElimina(StorageFinto):
    async def elimina(self, percorso: str) -> None:
        raise ErroreStorage("Storage: elimina non riuscita (HTTP 503)")


async def test_se_l_eliminazione_fallisce_lo_scontrino_resta_salvato_e_confermato(
    fabbrica: Fabbrica,
) -> None:
    storage = StorageCheNonElimina()
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma(fabbrica, storage, job_id)

    assert isinstance(esito, Confermata)
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "confermata"
    # L'originale resta: lo eliminerà la pulizia.
    assert f"{UID}/{job_id}" in storage.oggetti


async def test_una_seconda_conferma_non_crea_un_secondo_receipt(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    prima = await _conferma(fabbrica, storage, job_id)

    seconda = await _conferma(fabbrica, storage, job_id)

    assert seconda == prima
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    assert len(await _righe(fabbrica, "SELECT id FROM receipt_line")) == 5


async def test_due_conferme_concorrenti_creano_un_solo_receipt(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    prima, seconda = await asyncio.gather(
        _conferma(fabbrica, storage, job_id), _conferma(fabbrica, storage, job_id)
    )

    assert prima == seconda
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1


async def test_senza_data_la_conferma_e_bloccata_e_nulla_cambia(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, {**_json("con_sconto.json"), "data": None})

    esito = await _conferma(fabbrica, storage, job_id)

    assert esito == Bloccata("Per confermare servono data e ora: manca la data.")
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti


async def test_la_conferma_di_un_job_di_un_altro_utente_non_scrive_nulla(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await crea_profilo(fabbrica, ALTRO)

    esito = await _conferma(fabbrica, storage, job_id, user_id=ALTRO)

    assert esito == NonConfermabile()
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti


# Doppione alla conferma (ticket 13): la bozza corretta ritrova uno scontrino già salvato.

# La chiave di `con_sconto.json` è lidl, 02/11/2026 09:12, 10,09: con l'ora corretta in 18:45
# la bozza ritrova il `Receipt` qui sotto.
DOPPIONE = "Questo scontrino è già salvato: 02/11/2026 18:45, totale 10,09 €."


async def _receipt(fabbrica: Fabbrica, user_id: uuid.UUID = UID) -> uuid.UUID:
    """Un `Receipt` già salvato: lidl, 02/11/2026 18:45, 10,09 (inserito direttamente)."""
    await crea_profilo(fabbrica, user_id)
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=user_id,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 18, 45),
                totale=Decimal("10.09"),
            )
            .returning(Receipt.id)
        )
    assert receipt_id is not None
    return receipt_id


async def _conferma_corretta(
    fabbrica: Fabbrica, storage: StorageFinto, job_id: uuid.UUID, **correzioni: Any
) -> object:
    """Conferma la bozza estratta con le correzioni dell'utente, come fa la pagina."""
    job = await job_di_estrazione(fabbrica, user_id=UID, job_id=job_id)
    assert job is not None
    scontrino = scontrino_della_bozza(job.risultato or {}).model_copy(update=correzioni)
    return await conferma_bozza(
        fabbrica, storage, user_id=UID, job_id=job_id, scontrino=scontrino, adesso=ADESSO
    )


async def test_la_bozza_corretta_fino_a_uno_scontrino_gia_salvato_non_si_conferma(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _receipt(fabbrica)
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma_corretta(fabbrica, storage, job_id, ora=time(18, 45))

    assert isinstance(esito, Bloccata)
    assert esito.messaggio.startswith(DOPPIONE)
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    assert await _righe(fabbrica, "SELECT id FROM receipt_line") == []
    (job,) = await _righe(fabbrica, "SELECT stato, risultato FROM job WHERE id = :id", id=job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "da_confermare")
    assert f"{UID}/{job_id}" in storage.oggetti


async def test_la_bozza_senza_data_si_controlla_alla_conferma(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # A fine estrazione il controllo non era possibile: senza data, nessuna chiave.
    await _receipt(fabbrica)
    senza_data = {**_json("con_sconto.json"), "data": None, "ora": "18:45"}
    job_id = await _bozza(fabbrica, storage, senza_data)

    esito = await _conferma_corretta(fabbrica, storage, job_id, data=date(2026, 11, 2))

    assert isinstance(esito, Bloccata)
    assert esito.messaggio.startswith(DOPPIONE)
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"


async def test_la_stessa_chiave_di_un_receipt_dell_altro_utente_non_blocca(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _receipt(fabbrica, ALTRO)
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))

    esito = await _conferma_corretta(fabbrica, storage, job_id, ora=time(18, 45))

    assert isinstance(esito, Confermata)
    salvati = await _righe(fabbrica, "SELECT user_id FROM receipt ORDER BY user_id")
    assert {r["user_id"] for r in salvati} == {UID, ALTRO}


async def test_un_receipt_salvato_durante_la_conferma_la_rende_un_doppione(
    fabbrica: Fabbrica, storage: StorageFinto, database_url: str
) -> None:
    # Il `Receipt` con la stessa chiave nasce in un'altra transazione dopo il controllo della
    # conferma: la rete finale è il vincolo di unicità, e anche lì è un esito previsto.
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    engine = create_engine(database_url, pool_size=1)
    try:
        async with create_session_factory(engine)() as altra, altra.begin():
            await altra.execute(
                insert(Receipt).values(
                    user_id=UID,
                    catena="lidl",
                    data_ora=datetime(2026, 11, 2, 9, 12),
                    totale=Decimal("10.09"),
                )
            )
            conferma = asyncio.create_task(_conferma(fabbrica, storage, job_id))
            await _attendi_attesa_di_lock(fabbrica)
            assert not conferma.done()
    finally:
        await engine.dispose()

    esito = await conferma

    assert isinstance(esito, Bloccata)
    assert esito.messaggio.startswith(
        "Questo scontrino è già salvato: 02/11/2026 09:12, totale 10,09 €."
    )
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1
    assert await _righe(fabbrica, "SELECT id FROM receipt_line") == []
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti


async def _attendi_attesa_di_lock(fabbrica: Fabbrica) -> None:
    """Aspetta che una sessione sia ferma su un lock (l'inserimento sull'indice unico)."""
    for _ in range(100):
        (attesa,) = await _righe(
            fabbrica,
            "SELECT count(*) AS n FROM pg_stat_activity WHERE wait_event_type = 'Lock'",
        )
        if attesa["n"] > 0:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("nessuna sessione in attesa di un lock")


# Pagina del `Job`: utente di test di NiceGUI, login finto di `nicegui_main.py`.


async def _apri_bozza(user: User, job_id: uuid.UUID) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")
    await user.open(f"{PREFISSO_JOB}{job_id}")
    await user.should_see(marker="bozza")


async def test_dopo_la_conferma_la_pagina_mostra_lo_scontrino_confermato(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _apri_bozza(user, job_id)

    user.find(marker="conferma").click()

    await user.should_see("Scontrino confermato e salvato.", retries=ATTESA)
    await user.should_not_see(marker="bozza")
    assert len(await _righe(fabbrica, "SELECT id FROM receipt")) == 1


async def test_senza_ora_la_pagina_dice_che_la_conferma_e_bloccata(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, {**_json("con_sconto.json"), "ora": None})
    await _apri_bozza(user, job_id)

    user.find(marker="conferma").click()

    await user.should_see("Per confermare servono data e ora: manca l'ora.", retries=ATTESA)
    await user.should_see(marker="bozza")
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []


async def test_con_una_discrepanza_la_pagina_avvisa_e_la_conferma_riesce(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    # Il retry dell'estrazione ripete lo stesso JSON: la discrepanza resta.
    sbagliato = {**_json("con_sconto.json"), "totale": "11.09"}
    job_id = await _bozza(fabbrica, storage, sbagliato, sbagliato)
    await _apri_bozza(user, job_id)

    await user.should_see(marker="avviso-conferma")
    await user.should_see(
        "La somma non torna: confermando, lo scontrino si salva con la discrepanza."
    )
    user.find(marker="conferma").click()

    await user.should_see("Scontrino confermato e salvato.", retries=ATTESA)
    (receipt,) = await _righe(fabbrica, "SELECT totale FROM receipt")
    assert receipt["totale"] == Decimal("11.09")


def _campo(user: User, marker: str) -> Any:
    (elemento,) = user.find(marker=marker).elements
    return elemento


def _scrivi(user: User, marker: str, valore: Any) -> None:
    """Scrive nel campo come l'utente: il valore sostituisce quello di prima."""
    elemento = _campo(user, marker)
    with user.client:  # type: ignore[union-attr]
        elemento.value = valore


async def test_il_doppione_alla_conferma_lo_dice_la_pagina_e_le_correzioni_restano(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    gia_salvato = await _receipt(fabbrica)
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _apri_bozza(user, job_id)

    _scrivi(user, "campo-ora", "18:45")
    _scrivi(user, "riga-1-testo", "LATTE INTERO UHT 1L")
    user.find(marker="conferma").click()

    await user.should_see(DOPPIONE, retries=ATTESA)
    await user.should_see(marker="bozza")
    assert _campo(user, "campo-ora").value == "18:45"
    assert _campo(user, "riga-1-testo").value == "LATTE INTERO UHT 1L"
    assert [r["id"] for r in await _righe(fabbrica, "SELECT id FROM receipt")] == [gia_salvato]
    assert await _righe(fabbrica, "SELECT id FROM receipt_line") == []
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert job["risultato"]["esito"] == "da_confermare"
    assert f"{UID}/{job_id}" in storage.oggetti

    _scrivi(user, "campo-totale", "10,19")
    user.find(marker="conferma").click()

    await user.should_see("Scontrino confermato e salvato.", retries=ATTESA)
    (nuovo,) = await _righe(fabbrica, "SELECT * FROM receipt WHERE id != :id", id=gia_salvato)
    assert (nuovo["data_ora"], nuovo["totale"]) == (datetime(2026, 11, 2, 18, 45), Decimal("10.19"))
    testi = await _righe(fabbrica, "SELECT testo_grezzo FROM receipt_line")
    assert "LATTE INTERO UHT 1L" in {r["testo_grezzo"] for r in testi}


async def test_se_la_conferma_solleva_il_pulsante_torna_attivo_e_il_log_non_ha_dati(
    user: User, fabbrica: Fabbrica, storage: StorageFinto, caplog: pytest.LogCaptureFixture
) -> None:
    # Un errore del database a metà conferma: l'utente deve poter riprovare, e l'errore che
    # NiceGUI registra non porta righe, prezzi o data dello scontrino.
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _apri_bozza(user, job_id)
    async with fabbrica() as session, session.begin():
        await session.execute(text("ALTER TABLE receipt_line RENAME TO receipt_line_altrove"))

    user.find(marker="conferma").click()

    for _ in range(ATTESA):
        await asyncio.sleep(0.1)
        if _campo(user, "conferma").enabled:
            break
    assert _campo(user, "conferma").enabled
    await user.should_see(marker="bozza")
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    (errore,) = [r for r in caplog.get_records("call") if r.levelname == "ERROR"]
    assert "receipt_line" in errore.getMessage()
    for valore in ("LATTE PS UHT 1L", "2.58", "2026-11-02"):
        assert valore not in caplog.text
    caplog.clear()  # l'errore è atteso: il controllo del `user` di NiceGUI non deve vederlo


# --- Bozza scaduta prima della passata di pulizia ---------------------------------------------


async def _creata_il(fabbrica: Fabbrica, job_id: uuid.UUID, quando: datetime) -> None:
    async with fabbrica() as session, session.begin():
        await session.execute(
            text("UPDATE job SET creato_il = :quando WHERE id = :id"),
            {"quando": quando, "id": job_id},
        )


async def test_una_bozza_scaduta_non_si_conferma_anche_prima_della_pulizia(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _creata_il(fabbrica, job_id, ADESSO - timedelta(days=7, seconds=1))

    esito = await _conferma(fabbrica, storage, job_id)

    assert esito == NonConfermabile()
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    (job,) = await _righe(fabbrica, "SELECT stato, risultato FROM job WHERE id = :id", id=job_id)
    assert (job["stato"], job["risultato"]["esito"]) == ("done", "scaduta")


async def test_una_bozza_di_7_giorni_esatti_si_conferma_ancora(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _creata_il(fabbrica, job_id, ADESSO - timedelta(days=7))

    assert isinstance(await _conferma(fabbrica, storage, job_id), Confermata)


async def test_confermando_una_bozza_scaduta_la_pagina_dice_che_e_scaduta(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(fabbrica, storage, _json("con_sconto.json"))
    await _creata_il(fabbrica, job_id, ADESSO - timedelta(days=8))
    await _apri_bozza(user, job_id)

    user.find(marker="conferma").click()

    await user.should_see("Bozza scaduta: non è stata confermata entro 7 giorni.", retries=ATTESA)
    await user.should_not_see(marker="bozza")
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
