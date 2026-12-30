"""«I tuoi scontrini», conferma rapida e riepilogo (S6-2).

Utente di test di NiceGUI, Postgres usa e getta; `Job` e scontrini preparati nel database.
"""

import asyncio
import json
import sys
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda, crea_profilo
from spesometro_db.models import Job, Offer, Product, Receipt, ReceiptLine
from spesometro_db.volantini import TIPO_MATCHING_OFFERTE_VALIDE
from spesometro_web.matching import TIPO_MATCHING, payload_matching
from spesometro_web.salvataggio import crea_worker, pagina_elenco, pagina_riepilogo
from spesometro_web.salvataggio.caricamento import (
    Accodato,
    BozzaGiaAperta,
    Respinto,
    ricevi_scontrino,
)
from spesometro_web.salvataggio.letture import abbinamento_in_corso, lavori_in_elenco
from spesometro_web.salvataggio.vista_bozza import percorso_riepilogo
from spesometro_web.storage import StorageFinto
from sqlalchemy import insert, select, update

from apps.web.tests.integration.aiuti_volantini import (
    ADESSO,
    UID,
    Fabbrica,
    crea_flyer,
    crea_gruppo,
    entra,
)

ALTRO = uuid.UUID("99999999-8888-7777-6666-555555555555")
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
ATTESA = 30


def _bozza(esito: str = "da_confermare", **campi: Any) -> dict[str, Any]:
    grezza = json.loads((SINTETICI / "semplice.json").read_text()) | campi
    return {
        "estrazione_grezza": grezza,
        "esito": esito,
        "modello": "finto",
        "versione_prompt": "finto",
        "discrepanza": "0",
        "tentativi": 1,
        "consumo": {"input_token": 0, "output_token": 0},
    }


async def _job(
    fabbrica: Fabbrica,
    stato: str,
    risultato: dict[str, Any] | None = None,
    *,
    user_id: uuid.UUID = UID,
    giorni_fa: int = 0,
    tipo: str = "estrazione_scontrino",
    payload: dict[str, Any] | None = None,
) -> uuid.UUID:
    job_id = await accoda(
        fabbrica, user_id=user_id, tipo=tipo, payload=payload or {"impronta": uuid.uuid4().hex}
    )
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(stato=stato, risultato=risultato, creato_il=ADESSO - timedelta(days=giorni_fa))
        )
    return job_id


async def _scontrino(
    fabbrica: Fabbrica,
    *prodotti: uuid.UUID | None,
    user_id: uuid.UUID = UID,
    quando: datetime = datetime(2026, 11, 24, 18, 42),
) -> uuid.UUID:
    async with fabbrica() as session, session.begin():
        receipt_id = await session.scalar(
            insert(Receipt)
            .values(user_id=user_id, data_ora=quando, catena="lidl", totale=Decimal("9.99"))
            .returning(Receipt.id)
        )
        for product_id in prodotti:
            await session.execute(
                insert(ReceiptLine).values(
                    user_id=user_id,
                    receipt_id=receipt_id,
                    testo_grezzo="LATTE",
                    quantita=Decimal(1),
                    prezzo=Decimal("2.00"),
                    product_id=product_id,
                    fonte="scontrino",
                    fonte_id=receipt_id,
                )
            )
    return receipt_id


async def _latte(fabbrica: Fabbrica) -> tuple[uuid.UUID, uuid.UUID]:
    """Un prodotto da 1 litro e il suo gruppo."""
    gruppo = await crea_gruppo(fabbrica, "latte")
    async with fabbrica() as session, session.begin():
        prodotto = await session.scalar(
            insert(Product)
            .values(
                user_id=UID,
                nome="Latte",
                group_id=gruppo,
                unita_di_vendita="pezzo",
                dimensione_base=Decimal(1),
                unita_base="L",
                fonte="scontrino",
            )
            .returning(Product.id)
        )
    return prodotto, gruppo


async def _offerta(fabbrica: Fabbrica, group_id: uuid.UUID, testo: str, prezzo: str) -> None:
    flyer_id = await crea_flyer(fabbrica, UID)
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Offer).values(
                user_id=UID,
                flyer_id=flyer_id,
                pagina=1,
                testo_grezzo=testo,
                group_id=group_id,
                prezzo_confezione=Decimal(prezzo),
                prezzo_unitario=Decimal(prezzo),
                unita="L",
                confezione_quantita=Decimal(1),
                confezione_unita="L",
                validita_da=date(2026, 11, 23),
                validita_a=date(2026, 11, 29),
                fonte="volantino",
                fonte_id=flyer_id,
            )
        )


def _righe(user: User, contenitore: str) -> list[tuple[str, list[str]]]:
    """Ogni riga dell'elenco: dove porta e i suoi testi, nell'ordine della pagina."""
    (elenco,) = user.find(marker=contenitore).elements
    return [
        (riga.props["href"], [e.text for e in riga.default_slot.children])  # type: ignore[attr-defined]
        for riga in elenco.default_slot.children
    ]


# --- «I tuoi scontrini» ---------------------------------------------------------------------


async def test_l_elenco_ha_ogni_stato_con_il_suo_link_e_niente_di_altri(
    user: User, fabbrica: Fabbrica
) -> None:
    await crea_profilo(fabbrica, ALTRO)
    in_coda = await _job(fabbrica, "pending")
    da_confermare = await _job(fabbrica, "done", _bozza(), giorni_fa=6)
    senza_data = await _job(fabbrica, "done", _bozza(data=None), giorni_fa=7)
    scaduta = await _job(fabbrica, "done", _bozza("scaduta"), giorni_fa=9)
    fallito = await _job(fabbrica, "failed", giorni_fa=13)
    # Fuori: vecchi, chiusi, di altri, di un altro tipo.
    await _job(fabbrica, "failed", giorni_fa=15)
    await _job(fabbrica, "done", _bozza("scaduta"), giorni_fa=15)
    for esito in ("scartata", "duplicata", "confermata"):
        await _job(fabbrica, "done", _bozza(esito))
    await _job(fabbrica, "done", _bozza(), user_id=ALTRO)
    await _job(fabbrica, "failed", tipo=TIPO_MATCHING)
    salvato = await _scontrino(fabbrica)
    await _scontrino(fabbrica, user_id=ALTRO)
    await entra(user)

    await user.open("/scontrini")

    job = "/scontrini/job/"
    assert _righe(user, "lavori") == [
        (f"{job}{in_coda}", ["Scontrino", "25/11/2026", "In lettura…", ""]),
        (
            f"{job}{da_confermare}",
            ["Lidl", "02/11/2026", "Da confermare · scade domani", "11,40 €"],
        ),
        (
            f"{job}{senza_data}",
            ["Lidl", "data da scrivere", "Da confermare · scade oggi", "11,40 €"],
        ),
        (
            f"{job}{scaduta}",
            ["Scontrino", "16/11/2026", "Scaduto: non confermato in 7 giorni.", ""],
        ),
        (
            f"{job}{fallito}",
            ["Scontrino", "12/11/2026", "Non letto: riprova con un'altra foto.", ""],
        ),
    ]
    assert _righe(user, "salvati") == [
        (percorso_riepilogo(salvato), ["Lidl", "24/11/2026", "Salvato", "9,99 €"])
    ]
    await user.should_see(marker="foto-fotocamera")
    await user.should_not_see(marker="elenco-vuoto")


async def test_senza_scontrini_l_elenco_invita_alla_prima_foto(user: User) -> None:
    await entra(user)
    await user.open("/scontrini")

    await user.should_see(pagina_elenco.TESTO_VUOTO)
    await user.should_not_see(marker="lavori")
    await user.should_not_see(marker="salvati")


async def test_mostra_altri_aggiunge_i_successivi_finche_ce_ne_sono(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("spesometro_web.salvataggio.pagina_elenco.SCONTRINI_PER_VOLTA", 2)
    for giorno in range(1, 6):
        await _scontrino(fabbrica, quando=datetime(2026, 11, giorno, 10))
    await entra(user)
    await user.open("/scontrini")
    assert len(_righe(user, "salvati")) == 2

    user.find(marker="mostra-altri").click()
    await user.should_see("02/11/2026", retries=ATTESA)
    user.find(marker="mostra-altri").click()
    await user.should_see("01/11/2026", retries=ATTESA)

    assert [testi[1] for _, testi in _righe(user, "salvati")] == [
        f"0{giorno}/11/2026" for giorno in (5, 4, 3, 2, 1)
    ]
    await user.should_not_see(marker="mostra-altri")


async def test_i_lavori_in_elenco_sono_al_piu_cinquanta(fabbrica: Fabbrica) -> None:
    await crea_profilo(fabbrica, UID)
    for _ in range(51):
        await _job(fabbrica, "pending")
    assert len(await lavori_in_elenco(fabbrica, user_id=UID, adesso=ADESSO)) == 50


async def test_ricevi_scontrino_dice_che_cosa_e_successo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await crea_profilo(fabbrica, UID)
    foto = (SINTETICI / "semplice.png").read_bytes()

    async def ricevi(contenuto: bytes) -> object:
        return await ricevi_scontrino(
            fabbrica,
            storage,
            user_id=UID,
            contenuto=contenuto,
            content_type="image/png",
            adesso=ADESSO,
        )

    primo = await ricevi(foto)
    assert isinstance(primo, Accodato)
    assert await ricevi(foto) == BozzaGiaAperta(primo.job_id)
    respinto = await ricevi(b"\0\0\0\x18ftypheic" + b"\0" * 64)
    assert isinstance(respinto, Respinto) and "HEIC" in respinto.messaggio
    assert len(storage.oggetti) == 1


# --- Conferma rapida ------------------------------------------------------------------------


async def test_la_bozza_che_torna_si_conferma_con_un_tocco_e_porta_al_riepilogo(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _job(fabbrica, "done", _bozza())
    await entra(user)
    await user.open(f"/scontrini/job/{job_id}")

    await user.should_see("Lidl · 02/11/2026, 18:45")
    await user.should_see("La somma delle righe torna con il totale.")
    await user.should_not_see(marker="bozza")
    user.find(marker="conferma-rapida").click()

    await user.should_see("Scontrino salvato.", retries=ATTESA)
    async with fabbrica() as session:
        receipt_id = await session.scalar(select(Receipt.id))
        stati = set(await session.scalars(select(ReceiptLine.stato)))
    assert user.back_history[-1] == percorso_riepilogo(receipt_id)
    assert stati == {"auto"}

    # La pagina del `Job` resta e porta al riepilogo.
    await user.open(f"/scontrini/job/{job_id}")
    (link,) = user.find(marker="link-riepilogo").elements
    assert link.props["href"] == percorso_riepilogo(receipt_id)


async def test_due_tocchi_su_conferma_salvano_uno_scontrino_solo(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _job(fabbrica, "done", _bozza())
    await entra(user)
    await user.open(f"/scontrini/job/{job_id}")

    tasto = user.find(marker="conferma-rapida")
    tasto.click()
    await asyncio.sleep(0)
    (correzione,) = user.find(marker="apri-correzione").elements
    assert not correzione.enabled  # type: ignore[attr-defined]
    tasto.click()

    await user.should_see("Scontrino salvato.", retries=ATTESA)
    async with fabbrica() as session:
        assert len((await session.scalars(select(Receipt.id))).all()) == 1


async def test_se_la_conferma_rapida_e_bloccata_lo_dice_e_si_puo_correggere(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _job(fabbrica, "done", _bozza())
    async with fabbrica() as session, session.begin():  # lo stesso scontrino, già salvato
        await session.execute(
            insert(Receipt).values(
                user_id=UID,
                catena="lidl",
                data_ora=datetime(2026, 11, 2, 18, 45),
                totale=Decimal("11.40"),
            )
        )
    await entra(user)
    await user.open(f"/scontrini/job/{job_id}")

    user.find(marker="conferma-rapida").click()

    await user.should_see("già salvato", retries=ATTESA)
    for marker in ("conferma-rapida", "apri-correzione"):
        (tasto,) = user.find(marker=marker).elements
        assert tasto.enabled  # type: ignore[attr-defined]


async def test_col_database_giu_la_conferma_rapida_dice_di_riprovare(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def giu(*_: object, **__: object) -> None:
        raise ConnectionRefusedError("LATTE 2,58")

    # Il modulo com'è adesso: il `user` di NiceGUI ricarica il pacchetto a ogni test.
    monkeypatch.setattr(
        sys.modules["spesometro_web.salvataggio.vista_bozza"], "conferma_bozza", giu
    )
    job_id = await _job(fabbrica, "done", _bozza())
    await entra(user)
    await user.open(f"/scontrini/job/{job_id}")

    user.find(marker="conferma-rapida").click()

    await user.should_see("Non riesco a salvare adesso. Riprova tra poco.", retries=ATTESA)


async def test_correggi_qualcosa_apre_la_vista_completa_al_posto_di_quella_breve(
    user: User, fabbrica: Fabbrica
) -> None:
    job_id = await _job(fabbrica, "done", _bozza())
    await entra(user)
    await user.open(f"/scontrini/job/{job_id}")

    user.find(marker="apri-correzione").click()

    await user.should_see(marker="bozza")
    await user.should_not_see(marker="bozza-breve")
    await user.should_not_see(marker="data-oggi")  # la data c'è


async def test_senza_data_un_tocco_su_oggi_la_scrive(user: User, fabbrica: Fabbrica) -> None:
    job_id = await _job(fabbrica, "done", _bozza(data=None))
    await entra(user)
    await user.open(f"/scontrini/job/{job_id}")
    await user.should_not_see(marker="bozza-breve")
    await user.should_see("Manca la data: scrivila com'è sullo scontrino.")

    user.find(marker="data-oggi").click()

    await user.should_see("Data: 25/11/2026")
    await user.should_not_see("Manca la data: scrivila com'è sullo scontrino.")
    user.find(marker="conferma").click()
    await user.should_see("Scontrino salvato.", retries=ATTESA)


# --- Riepilogo ------------------------------------------------------------------------------


async def test_il_riepilogo_dice_i_prodotti_in_offerta_e_li_mostra(
    user: User, fabbrica: Fabbrica
) -> None:
    latte, gruppo = await _latte(fabbrica)
    altro_gruppo = await crea_gruppo(fabbrica, "olio")
    await _offerta(fabbrica, gruppo, "Latte in offerta", "0.99")
    await _offerta(fabbrica, altro_gruppo, "Olio in offerta", "4.99")
    receipt_id = await _scontrino(fabbrica, latte)
    await entra(user)

    await user.open(percorso_riepilogo(receipt_id))

    await user.should_see("Lidl · 24/11/2026, 18:42 · 1 prodotto · 9,99 €")
    await user.should_see("1 di questi prodotti è in offerta questa settimana.")
    await user.should_see("Latte in offerta")
    await user.should_not_see("Olio in offerta")
    await user.should_see(pagina_riepilogo.TESTO_PRIMO)


async def test_senza_offerte_e_col_secondo_scontrino_il_riepilogo_e_breve(
    user: User, fabbrica: Fabbrica
) -> None:
    latte, _ = await _latte(fabbrica)
    await _scontrino(fabbrica, latte, quando=datetime(2026, 11, 1, 10))
    receipt_id = await _scontrino(fabbrica, latte)
    await entra(user)

    await user.open(percorso_riepilogo(receipt_id))

    await user.should_see(pagina_riepilogo.TESTO_NESSUNA_OFFERTA)
    await user.should_not_see(pagina_riepilogo.TESTO_PRIMO)


async def test_il_riepilogo_aspetta_l_abbinamento_e_si_aggiorna_da_solo(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("spesometro_web.salvataggio.pagina_riepilogo.INTERVALLO_S", 0.1)
    await _latte(fabbrica)
    receipt_id = await _scontrino(fabbrica, None)
    job_id = await _job(
        fabbrica, "pending", tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, 1)
    )
    await entra(user)
    await user.open(percorso_riepilogo(receipt_id))
    await user.should_see(pagina_riepilogo.TESTO_IN_CORSO)

    async with fabbrica() as session, session.begin():
        await session.execute(update(Job).where(Job.id == job_id).values(stato="done"))

    await user.should_see(pagina_riepilogo.TESTO_NESSUNA_OFFERTA, retries=ATTESA)
    await user.should_not_see(pagina_riepilogo.TESTO_IN_CORSO)


async def test_se_ci_mette_troppo_il_riepilogo_smette_di_rileggere(
    user: User, fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("spesometro_web.salvataggio.pagina_riepilogo.INTERVALLO_S", 0.05)
    monkeypatch.setattr("spesometro_web.salvataggio.pagina_riepilogo.RILETTURE_MASSIME", 2)
    await crea_profilo(fabbrica, UID)
    receipt_id = await _scontrino(fabbrica, None)
    await _job(fabbrica, "pending", tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, 1))
    await entra(user)

    await user.open(percorso_riepilogo(receipt_id))

    await user.should_see(pagina_riepilogo.TESTO_TROPPO_TEMPO, retries=ATTESA)


async def test_un_abbinamento_fallito_si_dice(user: User, fabbrica: Fabbrica) -> None:
    receipt_id = await _scontrino(fabbrica, None)
    await _job(fabbrica, "failed", tipo=TIPO_MATCHING, payload=payload_matching(receipt_id, 1))
    await entra(user)

    await user.open(percorso_riepilogo(receipt_id))

    await user.should_see(pagina_riepilogo.TESTO_FALLITO)


async def test_il_riepilogo_di_altri_inesistente_o_senza_id_non_esiste(
    user: User, fabbrica: Fabbrica
) -> None:
    await crea_profilo(fabbrica, ALTRO)
    altrui = await _scontrino(fabbrica, user_id=ALTRO)
    await entra(user)

    for fine in (altrui, uuid.uuid4(), "non-un-id"):
        risposta = await user.http_client.get(f"/scontrini/salvato/{fine}")
        assert risposta.status_code == 404
        assert "Pagina non trovata" in risposta.text


async def test_abbinamento_in_corso_guarda_lo_scontrino_e_l_utente_giusti(
    fabbrica: Fabbrica,
) -> None:
    await crea_profilo(fabbrica, UID)
    await crea_profilo(fabbrica, ALTRO)
    mio, altro_mio = uuid.uuid4(), uuid.uuid4()

    async def in_corso() -> bool:
        return await abbinamento_in_corso(fabbrica, user_id=UID, receipt_id=mio)

    await _job(fabbrica, "running", tipo=TIPO_MATCHING, payload=payload_matching(altro_mio, 1))
    await _job(fabbrica, "done", tipo=TIPO_MATCHING, payload=payload_matching(mio, 1))
    await _job(fabbrica, "pending", tipo=TIPO_MATCHING_OFFERTE_VALIDE, user_id=ALTRO)
    assert await in_corso() is False

    await _job(fabbrica, "running", tipo=TIPO_MATCHING_OFFERTE_VALIDE)
    assert await in_corso() is True


async def test_dalla_foto_nella_barra_alla_pagina_del_job(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await entra(user)
    uploader = user.find(marker="caricamento-barra").elements.pop()
    assert isinstance(uploader, ui.upload)
    foto = (SINTETICI / "semplice.png").read_bytes()

    await uploader.handle_uploads([ui.upload.SmallFileUpload("s.png", "image/png", foto)])

    await user.should_see("Estrazione in attesa", retries=ATTESA)
    worker = crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto(
            [risposta_finta(json.loads((SINTETICI / "semplice.json").read_text()))]
        ),
        orologio=lambda: ADESSO,
    )
    assert await worker.passo() is True
    await user.should_see(marker="conferma-rapida", retries=ATTESA)
