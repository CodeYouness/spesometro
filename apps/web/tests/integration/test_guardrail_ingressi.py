"""Guardrail agli ingressi (spec guardrail S4, ticket 03, ADR 0030).

Utente di test di NiceGUI, Postgres usa e getta, Storage finti. Il consumo si prepara scrivendo
`Job` con `creato_il` attorno all'orologio fisso dei test (`ADESSO`, 25/11 12:00 UTC = 13:00 in
Italia). Per ogni ingresso: oltre un limite il messaggio, nulla nello Storage e nessun `Job`
nuovo; entro i limiti l'azione procede come prima. Dati sintetici.
"""

import logging
import uuid
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from nicegui import app as nicegui_app
from nicegui import ui
from nicegui.testing import User
from spesometro_core.guardrail import MESSAGGIO_SESSIONE_NON_VALIDA
from spesometro_db import accoda, completa, crea_profilo, prendi_prossimo
from spesometro_db.models import Job, Receipt, ReceiptLine
from spesometro_db.models import User as Profilo
from spesometro_db.volantini import TIPO_PREPARAZIONE
from spesometro_web.config import Impostazioni
from spesometro_web.guardrail import lettura_lavori_di_oggi
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, update

from apps.web.tests.integration.aiuti_bozza import vista_completa
from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    ATTESA,
    UID,
    Fabbrica,
    compila_testata,
    crea_flyer,
    entra,
    immagini,
    invia,
    righe,
)
from apps.web.tests.test_config import COMPLETE

SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
ALTRO = uuid.UUID("99999999-8888-7777-6666-555555555555")

TETTO_UTENTE = "Hai raggiunto il limite di spesa di oggi (1,00 $). Riprova domani."
ALLARME_GLOBALE = "Spesometro ha raggiunto il limite di spesa di oggi per tutti. Riprova domani."


@pytest.fixture
def account_demo() -> Iterator[None]:
    nicegui_app.state.demo_user_id_di_test = UID
    yield
    del nicegui_app.state.demo_user_id_di_test


async def _job(
    fabbrica: Fabbrica,
    *,
    user_id: uuid.UUID = UID,
    tipo: str = "estrazione_scontrino",  # nella quota; a 1 h fa è fuori dai caricamenti
    costo: str | None = None,
    fa: timedelta = timedelta(hours=1),
    quanti: int = 1,
    **altri: Any,
) -> None:
    """`quanti` `Job` `done` creati `fa` prima di `ADESSO`, con il costo nel `risultato`."""
    await crea_profilo(fabbrica, user_id)
    valori = {
        "user_id": user_id,
        "tipo": tipo,
        "payload": {},
        "stato": "done",
        "risultato": None if costo is None else {"costo_usd": costo},
        "creato_il": ADESSO - fa,
    } | altri
    async with fabbrica() as session, session.begin():
        for _ in range(quanti):
            await session.execute(insert(Job).values(**valori))


async def _numero_job(fabbrica: Fabbrica) -> int:
    return len(await righe(fabbrica, "SELECT id FROM job"))


async def _carica_scontrino(user: User) -> None:
    contenuto = (SINTETICI / "semplice.png").read_bytes()
    await user.open("/scontrini/carica")
    caricamento = user.find(marker="caricamento").elements.pop()
    assert isinstance(caricamento, ui.upload)
    await caricamento.handle_uploads(
        [ui.upload.SmallFileUpload("semplice.png", "image/png", contenuto)]
    )


# --- Caricamento di uno scontrino -------------------------------------------------------------


async def test_oltre_il_tetto_utente_lo_scontrino_e_respinto_senza_storage_ne_job(
    user: User,
    fabbrica: Fabbrica,
    storage: StorageFinto,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("spesometro_db.guardrail._segnalati", set())  # un avviso al giorno
    await _job(fabbrica, costo="1.00")
    await entra(user)

    with caplog.at_level(logging.WARNING, logger="spesometro_db.guardrail"):
        await _carica_scontrino(user)
        await user.should_see(TETTO_UTENTE, retries=ATTESA)

    assert storage.oggetti == {}
    assert await _numero_job(fabbrica) == 1
    assert any(
        "tetto_utente" in r.getMessage() and str(UID) in r.getMessage() for r in caplog.records
    )


async def test_da_un_conto_bloccato_lo_scontrino_e_respinto_senza_storage_ne_job(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await entra(user)
    async with fabbrica() as session, session.begin():
        await session.execute(update(Profilo).where(Profilo.id == UID).values(bloccato_il=ADESSO))

    await _carica_scontrino(user)

    await user.should_see(MESSAGGIO_SESSIONE_NON_VALIDA, retries=ATTESA)
    assert storage.oggetti == {}
    assert await _numero_job(fabbrica) == 0


async def test_all_allarme_globale_lo_scontrino_e_respinto(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _job(fabbrica, user_id=ALTRO, costo="5.00")
    await entra(user)

    await _carica_scontrino(user)

    await user.should_see(ALLARME_GLOBALE, retries=ATTESA)
    assert storage.oggetti == {}
    assert await _numero_job(fabbrica) == 1


async def test_al_decimo_caricamento_dell_ora_si_dice_quando_riprovare(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _job(fabbrica, tipo="estrazione_scontrino", fa=timedelta(minutes=50))
    await _job(fabbrica, tipo="preparazione_volantino", fa=timedelta(minutes=5), quanti=9)
    await entra(user)

    await _carica_scontrino(user)

    # Il più vecchio alle 11:10 UTC: si libera alle 12:10 UTC, le 13:10 in Italia.
    await user.should_see(
        "Hai caricato 10 file nell'ultima ora. Puoi riprovare alle 13:10.", retries=ATTESA
    )
    assert storage.oggetti == {}
    assert await _numero_job(fabbrica) == 10


async def test_entro_i_limiti_lo_scontrino_si_carica_come_prima(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _job(fabbrica, costo="0.98")
    await _job(fabbrica, tipo="estrazione_scontrino", fa=timedelta(minutes=5), quanti=9)
    await entra(user)

    await _carica_scontrino(user)

    await user.should_see(marker="stato-job", retries=ATTESA)
    assert len(storage.oggetti) == 1
    assert await _numero_job(fabbrica) == 11


async def test_alla_quota_del_giorno_lo_scontrino_e_respinto(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _job(fabbrica, fa=timedelta(hours=3), quanti=15)
    await entra(user)

    await _carica_scontrino(user)

    await user.should_see("Hai caricato i 15 scontrini di oggi. Riprova domani.", retries=ATTESA)
    assert storage.oggetti == {}
    assert await _numero_job(fabbrica) == 15


DA_CONFERMARE = {"esito": "da_confermare"}
BOZZE_APERTE = (
    "Hai già 10 scontrini da confermare: conferma o scarta quelli prima di caricarne altri."
)


async def test_con_dieci_bozze_aperte_lo_scontrino_e_respinto(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    for _ in range(10):
        await _bozza_da_confermare(fabbrica, fa=timedelta(days=2))
    await entra(user)

    await _carica_scontrino(user)

    await user.should_see(BOZZE_APERTE, retries=ATTESA)
    assert storage.oggetti == {}
    assert await _numero_job(fabbrica) == 10


async def test_demo_le_bozze_aperte_dei_visitatori_non_fermano_il_caricamento(
    account_demo: None, user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    for _ in range(12):
        await _bozza_da_confermare(fabbrica, fa=timedelta(days=2))
    await entra(user)

    await _carica_scontrino(user)

    await user.should_see(marker="stato-job", retries=ATTESA)
    assert await _numero_job(fabbrica) == 13


# --- Caricamento di un volantino --------------------------------------------------------------


async def test_oltre_il_tetto_il_volantino_e_respinto_senza_storage_ne_job(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _job(fabbrica, costo="1.75")
    await entra(user)

    await invia(user, immagini(2))

    await user.should_see(TETTO_UTENTE, retries=ATTESA)
    assert storage_volantini.oggetti == {}
    assert await _numero_job(fabbrica) == 1


async def test_i_caricamenti_contano_scontrini_e_volantini_insieme(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _job(fabbrica, tipo="estrazione_scontrino", fa=timedelta(minutes=30), quanti=10)
    await entra(user)

    await invia(user, immagini(1))

    await user.should_see("Puoi riprovare alle 13:30.", retries=ATTESA)
    assert storage_volantini.oggetti == {}


async def test_con_tre_preparazioni_aperte_il_volantino_e_respinto(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    await _job(
        fabbrica,
        tipo=TIPO_PREPARAZIONE,
        fa=timedelta(days=1),
        quanti=3,
        risultato=DA_CONFERMARE,
    )
    await entra(user)

    await invia(user, immagini(1))

    await user.should_see(
        "Hai già 3 volantini da confermare: conferma o scarta quelli prima di caricarne altri.",
        retries=ATTESA,
    )
    assert storage_volantini.oggetti == {}
    assert await _numero_job(fabbrica) == 3


# --- Conferma di un volantino: un `Job` per pagina, quota demo -------------------------------


async def _preparazione_da_confermare(
    fabbrica: Fabbrica, storage_volantini: StorageFinto, pagine: int
) -> uuid.UUID:
    """Una preparazione `done` con la testata da confermare, senza passare dal caricamento (il
    suo `Job` ha `creato_il` reale, fuori dal giorno dell'orologio dei test)."""
    await crea_profilo(fabbrica, UID)
    job_id = await accoda(
        fabbrica, user_id=UID, tipo=TIPO_PREPARAZIONE, payload={"impronta": uuid.uuid4().hex}
    )
    preso = await prendi_prossimo(fabbrica, [TIPO_PREPARAZIONE], adesso=ADESSO)
    assert preso is not None and preso.id == job_id
    percorsi = [f"{UID}/{job_id}/pagina-{n:03d}" for n in range(1, pagine + 1)]
    for percorso in percorsi:
        await storage_volantini.carica(percorso, b"pagina", "image/png")
    await completa(
        fabbrica,
        job_id,
        {"esito": "da_confermare", "pagine": percorsi, "numero_pagine": pagine, "testata": None},
    )
    return job_id


async def _conferma(user: User, job_id: uuid.UUID) -> None:
    await user.open(f"/volantini/preparazione/{job_id}")
    await user.should_see(marker="conferma-testata", retries=ATTESA)
    compila_testata(user)
    user.find(marker="conferma-testata").click()


async def test_demo_un_volantino_che_sforerebbe_la_quota_e_respinto_alla_conferma(
    account_demo: None, user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=6)
    await _job(fabbrica, quanti=25)
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see(
        "L'account demo ha usato i 30 lavori di oggi (questo ne chiede 6). Riprova domani.",
        retries=ATTESA,
    )
    assert await righe(fabbrica, "SELECT id FROM flyer") == []
    assert (
        await righe(fabbrica, "SELECT id FROM job WHERE tipo = 'estrazione_pagina_volantino'") == []
    )
    [preparazione] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert preparazione["risultato"]["esito"] == "da_confermare"


async def test_demo_un_volantino_che_sta_nella_quota_si_conferma(
    account_demo: None, user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=5)
    await _job(fabbrica, quanti=25)
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see(marker="volantino-catena", retries=ATTESA)
    pagine = await righe(fabbrica, "SELECT id FROM job WHERE tipo = 'estrazione_pagina_volantino'")
    assert len(pagine) == 5


async def test_la_conferma_non_conta_come_caricamento(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=2)
    await _job(fabbrica, tipo="estrazione_scontrino", fa=timedelta(minutes=5), quanti=10)
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see(marker="volantino-catena", retries=ATTESA)


async def test_oltre_il_tetto_la_conferma_e_respinta(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=2)
    await _job(fabbrica, costo="1.60")
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see(TETTO_UTENTE, retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM flyer") == []


async def test_oltre_la_quota_di_pagine_la_conferma_dice_quante_ne_restano(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=12)
    await _job(fabbrica, tipo="estrazione_pagina_volantino", quanti=170)
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see(
        "Oggi puoi ancora leggere 10 pagine di volantino (questo ne ha 12). "
        "Riprova domani o carica meno pagine.",
        retries=ATTESA,
    )
    assert await righe(fabbrica, "SELECT id FROM flyer") == []


# --- I limiti dalle variabili d'ambiente valgono negli ingressi e nelle pagine -----------------


@pytest.fixture
def limiti_da_variabili() -> Iterator[None]:
    """Gli stessi passaggi dell'app: variabili → `Impostazioni` → `mount_ui`."""
    nicegui_app.state.limiti_di_test = Impostazioni.da_ambiente(
        COMPLETE
        | {"QUOTA_PAGINE_GIORNO": "3", "TETTO_UTENTE_USD": "0.50", "ALLARME_GLOBALE_USD": "2"}
    ).limiti
    yield
    del nicegui_app.state.limiti_di_test


async def test_la_quota_di_pagine_dalla_variabile_vale_alla_conferma(
    limiti_da_variabili: None, user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=4)
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see("Oggi puoi ancora leggere 3 pagine di volantino", retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM flyer") == []


@pytest.mark.parametrize(("pagato", "attende"), [("1.99", False), ("2.00", True)])
async def test_l_allarme_dalla_variabile_vale_nella_lettura_delle_pagine(
    limiti_da_variabili: None, user: User, fabbrica: Fabbrica, pagato: str, attende: bool
) -> None:
    await _job(fabbrica, user_id=ALTRO, costo=pagato)
    job_id = await accoda(fabbrica, user_id=UID, tipo="estrazione_scontrino", payload={})
    await entra(user)

    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see(marker="stato-job", retries=ATTESA)
    testo = "Estrazione in attesa: limite di spesa di oggi raggiunto"
    if attende:
        await user.should_see(testo)
    else:
        await user.should_not_see(testo)


async def test_la_conferma_di_un_volantino_conta_il_costo_previsto_delle_pagine(
    user: User, fabbrica: Fabbrica, storage_volantini: StorageFinto
) -> None:
    job_id = await _preparazione_da_confermare(fabbrica, storage_volantini, pagine=10)
    await _job(fabbrica, costo="0.98")  # più 10 pagine a 0,003 $: 1,01 $
    await entra(user)

    await _conferma(user, job_id)

    await user.should_see(TETTO_UTENTE, retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM flyer") == []


# --- Conferma di uno scontrino: tetti di spesa dentro la transazione ----------------------------


async def _bozza_da_confermare(
    fabbrica: Fabbrica, quante_righe: int = 2, fa: timedelta = timedelta(hours=1)
) -> uuid.UUID:
    grezza = {
        "catena": "lidl",
        "data": "2026-11-24",
        "ora": "09:12",
        "totale": f"{quante_righe}.00",
        "righe": [
            {"testo_grezzo": f"PANE {n}", "quantita": "1", "prezzo": "1.00"}
            for n in range(quante_righe)
        ],
        "sconti_scontrino": [],
    }
    job_id = uuid.uuid4()
    await _job(
        fabbrica,
        id=job_id,
        fa=fa,
        payload={"impronta": "a" * 64},
        risultato={
            "estrazione_grezza": grezza,
            "modello": "claude-haiku-5-5",
            "versione_prompt": "v",
            "discrepanza": "0",
            "tentativi": 1,
            "costo_usd": "0",
            **DA_CONFERMARE,
        },
    )
    return job_id


async def _conferma_scontrino(user: User, job_id: uuid.UUID) -> None:
    await user.open(f"/scontrini/job/{job_id}")
    await vista_completa(user)
    user.find(marker="conferma").click()


@pytest.mark.parametrize(
    ("costo", "confermato"),
    # Due righe da abbinare: 0,005 + 2 × 0,0005 = 0,006 $ previsti.
    [("0.994", True), ("0.9941", False), ("1.00", False)],
)
async def test_la_conferma_di_uno_scontrino_rispetta_il_tetto_e_lascia_la_bozza_com_e(
    user: User, fabbrica: Fabbrica, costo: str, confermato: bool
) -> None:
    job_id = await _bozza_da_confermare(fabbrica)
    [prima] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    await _job(fabbrica, costo=costo)
    await entra(user)

    await _conferma_scontrino(user, job_id)

    await user.should_see("Scontrino salvato." if confermato else TETTO_UTENTE, retries=ATTESA)
    assert len(await righe(fabbrica, "SELECT id FROM receipt")) == int(confermato)
    assert len(await righe(fabbrica, MATCHING)) == int(confermato)
    [dopo] = await righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    assert (dopo == prima) is not confermato


async def test_all_allarme_globale_la_conferma_di_uno_scontrino_e_respinta(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _bozza_da_confermare(fabbrica)
    await _job(fabbrica, user_id=ALTRO, costo="5")
    await entra(user)

    await _conferma_scontrino(user, job_id)

    await user.should_see(ALLARME_GLOBALE, retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM receipt") == []


async def test_una_bozza_con_troppe_righe_dice_quante_toglierne(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _bozza_da_confermare(fabbrica, quante_righe=151)
    await entra(user)

    await _conferma_scontrino(user, job_id)

    await user.should_see("questo ne ha 151: togline 1 per confermare.", retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM receipt") == []


# --- «Riprova» del matching in home -----------------------------------------------------------


async def _scontrino_da_abbinare(fabbrica: Fabbrica) -> uuid.UUID:
    await crea_profilo(fabbrica, UID)
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(
                user_id=UID,
                data_ora=ADESSO.replace(tzinfo=None) - timedelta(days=1),
                catena="lidl",
                totale=Decimal("9.99"),
            )
            .returning(Receipt.id)
        )
        await session.execute(
            insert(ReceiptLine).values(
                user_id=UID,
                receipt_id=receipt_id,
                testo_grezzo="LATTE PS",
                quantita=Decimal("1"),
                prezzo=Decimal("1.00"),
                fonte="scontrino",
                fonte_id=receipt_id,
            )
        )
    return receipt_id


MATCHING = "SELECT id FROM job WHERE tipo = 'matching_scontrino' AND stato = 'pending'"


async def test_oltre_il_tetto_riprova_non_accoda_il_matching(
    user: User, fabbrica: Fabbrica
) -> None:
    receipt_id = await _scontrino_da_abbinare(fabbrica)
    await _job(fabbrica, costo="1.00")
    await entra(user)
    await user.open("/")

    user.find(marker=f"riprova-{receipt_id}").click()

    await user.should_see(TETTO_UTENTE, retries=ATTESA)
    assert await righe(fabbrica, MATCHING) == []


async def test_entro_i_limiti_riprova_accoda_il_matching(user: User, fabbrica: Fabbrica) -> None:
    receipt_id = await _scontrino_da_abbinare(fabbrica)
    await _job(fabbrica, costo="0.10")
    await entra(user)
    await user.open("/")

    user.find(marker=f"riprova-{receipt_id}").click()

    await user.should_see("Abbinamento rimesso in coda.", retries=ATTESA)
    assert len(await righe(fabbrica, MATCHING)) == 1


async def test_demo_a_quota_piena_riprova_accoda_lo_stesso(
    account_demo: None, user: User, fabbrica: Fabbrica
) -> None:
    receipt_id = await _scontrino_da_abbinare(fabbrica)
    await _job(fabbrica, quanti=30)
    await entra(user)
    await user.open("/")

    user.find(marker=f"riprova-{receipt_id}").click()

    await user.should_see("Abbinamento rimesso in coda.", retries=ATTESA)
    assert len(await righe(fabbrica, MATCHING)) == 1


async def test_con_la_coda_fino_al_tetto_riprova_chiede_di_aspettare(
    user: User, fabbrica: Fabbrica
) -> None:
    receipt_id = await _scontrino_da_abbinare(fabbrica)
    await _job(fabbrica, tipo="matching_volantino", stato="pending", quanti=34)  # 1,02 $ previsti
    await entra(user)
    await user.open("/")

    user.find(marker=f"riprova-{receipt_id}").click()

    await user.should_see("Aspetta che finiscano e riprova.", retries=ATTESA)
    assert await righe(fabbrica, MATCHING) == []


async def test_al_tetto_e_un_prodotto_lascia_la_riga_messa_da_parte(
    user: User, fabbrica: Fabbrica
) -> None:
    await _scontrino_da_abbinare(fabbrica)
    async with fabbrica() as session, session.begin():
        await session.execute(update(ReceiptLine).values(non_prodotto=True))
    [riga] = await righe(fabbrica, "SELECT id FROM receipt_line")
    await _job(fabbrica, costo="1.00")
    await entra(user)
    await user.open("/revisione")

    user.find(marker=f"e-un-prodotto-{riga['id']}").click()

    await user.should_see(TETTO_UTENTE, retries=ATTESA)
    [dopo] = await righe(fabbrica, "SELECT non_prodotto FROM receipt_line")
    assert dopo["non_prodotto"] is True
    assert await righe(fabbrica, MATCHING) == []


# --- «Riabbina le offerte» e «Riprova le pagine fallite» --------------------------------------


async def test_demo_a_quota_piena_riabbina_accoda_lo_stesso(
    account_demo: None, user: User, fabbrica: Fabbrica
) -> None:
    await crea_profilo(fabbrica, UID)
    flyer_id = await crea_flyer(fabbrica, UID)
    await _job(fabbrica, quanti=30)
    await entra(user)
    await user.open(f"/volantini/{flyer_id}")

    user.find(marker="riabbina-offerte").click()

    await user.should_see("Riabbinamento delle offerte in coda", retries=ATTESA)


async def test_oltre_il_tetto_riabbina_non_accoda_nulla(user: User, fabbrica: Fabbrica) -> None:
    await crea_profilo(fabbrica, UID)
    flyer_id = await crea_flyer(fabbrica, UID)
    await _job(fabbrica, user_id=ALTRO, costo="5")
    await entra(user)
    await user.open(f"/volantini/{flyer_id}")

    user.find(marker="riabbina-offerte").click()

    await user.should_see(ALLARME_GLOBALE, retries=ATTESA)
    assert await righe(fabbrica, "SELECT id FROM job WHERE tipo = 'matching_volantino'") == []


async def test_entro_i_limiti_riabbina_accoda(user: User, fabbrica: Fabbrica) -> None:
    await crea_profilo(fabbrica, UID)
    flyer_id = await crea_flyer(fabbrica, UID)
    await entra(user)
    await user.open(f"/volantini/{flyer_id}")

    user.find(marker="riabbina-offerte").click()

    await user.should_see("Riabbinamento delle offerte in coda", retries=ATTESA)


async def _pagina_fallita(fabbrica: Fabbrica) -> uuid.UUID:
    await crea_profilo(fabbrica, UID)
    flyer_id = await crea_flyer(fabbrica, UID)
    await _job(
        fabbrica,
        tipo="estrazione_pagina_volantino",
        stato="failed",
        payload={"flyer_id": str(flyer_id), "pagina": 1, "percorso": "x"},
    )
    return flyer_id


async def _stati_delle_pagine(fabbrica: Fabbrica) -> list[str]:
    stati = await righe(
        fabbrica, "SELECT stato FROM job WHERE tipo = 'estrazione_pagina_volantino'"
    )
    return [s["stato"] for s in stati]


async def test_demo_a_quota_piena_le_pagine_fallite_si_riprovano_lo_stesso(
    account_demo: None, user: User, fabbrica: Fabbrica
) -> None:
    """Code review: la riprova rimette in coda `Job` già contati (il conteggio è su `creato_il`),
    quindi non consuma la quota ed entra con 0 lavori, come «Riprova» e «Riabbina»."""
    flyer_id = await _pagina_fallita(fabbrica)
    await _job(fabbrica, quanti=29)  # con la pagina fallita, 30/30
    await entra(user)
    await user.open(f"/volantini/{flyer_id}")

    user.find(marker="riprova-pagine").click()

    await user.should_see("Pagine di nuovo in coda: 1", retries=ATTESA)
    assert await _stati_delle_pagine(fabbrica) == ["pending"]


async def test_oltre_il_tetto_le_pagine_fallite_restano_fallite(
    user: User, fabbrica: Fabbrica
) -> None:
    flyer_id = await _pagina_fallita(fabbrica)
    await _job(fabbrica, user_id=ALTRO, costo="5")
    await entra(user)
    await user.open(f"/volantini/{flyer_id}")

    user.find(marker="riprova-pagine").click()

    await user.should_see(ALLARME_GLOBALE, retries=ATTESA)
    assert await _stati_delle_pagine(fabbrica) == ["failed"]


async def test_demo_i_lavori_di_oggi_contano_solo_la_quota(fabbrica: Fabbrica) -> None:
    await _job(fabbrica, quanti=4)
    await _job(fabbrica, tipo="matching_scontrino", quanti=6)
    await _job(fabbrica, tipo="embedding_offerte")

    leggi = lettura_lavori_di_oggi(fabbrica, lambda: ADESSO)

    assert await leggi(UID) == 4
