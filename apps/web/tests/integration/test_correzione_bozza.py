"""Correzione della bozza nella pagina del `Job` (ticket 12).

Utente di test di NiceGUI, Postgres usa e getta, Storage finto, worker con `ProviderFinto`
(la risposta è il JSON sintetico). Si corregge dai campi della pagina, si conferma e si guarda
ciò che vede l'utente e ciò che c'è nel database.
"""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.storage import StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.web.tests.integration.aiuti_bozza import vista_completa

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"
PREFISSO_JOB = "/scontrini/job/"
ATTESA = 20  # tentativi da 0,1 s: la conferma scrive sul database
CONFERMATO = "Scontrino salvato."

type Fabbrica = async_sessionmaker[AsyncSession]


def _json(nome: str = "con_sconto.json") -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


async def _bozza(
    user: User, fabbrica: Fabbrica, storage: StorageFinto, *risposte: dict[str, Any]
) -> uuid.UUID:
    """Una bozza `da_confermare` di `UID`, estratta dal worker e aperta nella pagina."""
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "con_sconto.png").read_bytes(),
        content_type="image/png",
    )
    provider = ProviderFinto([risposta_finta(r) for r in (risposte or (_json(),))])
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )
    assert await worker.passo() is True
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)
    await user.open(f"{PREFISSO_JOB}{job_id}")
    await vista_completa(user)
    return job_id


def _campo(user: User, marker: str) -> ui.element:
    (elemento,) = user.find(marker=marker).elements
    return elemento


def _scrivi(user: User, marker: str, valore: Any) -> None:
    """Scrive nel campo come l'utente: il valore sostituisce quello di prima."""
    elemento = _campo(user, marker)
    assert isinstance(elemento, ui.element)
    with user.client:  # type: ignore[union-attr]
        elemento.value = valore  # type: ignore[attr-defined]


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _risultato(fabbrica: Fabbrica, job_id: uuid.UUID) -> dict[str, Any]:
    (job,) = await _righe(fabbrica, "SELECT risultato FROM job WHERE id = :id", id=job_id)
    return job["risultato"]


async def test_catena_data_ora_e_totale_corretti_finiscono_nel_receipt(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)

    _scrivi(user, "campo-catena", "eurospin")
    _scrivi(user, "campo-data", "2026-11-03")
    _scrivi(user, "campo-ora", "18:45")
    _scrivi(user, "campo-totale", "10,59")
    user.find(marker="conferma").click()

    await user.should_see(CONFERMATO, retries=ATTESA)
    (receipt,) = await _righe(fabbrica, "SELECT * FROM receipt")
    assert receipt["catena"] == "eurospin"
    assert receipt["data_ora"] == datetime(2026, 11, 3, 18, 45)
    assert receipt["totale"] == Decimal("10.59")
    grezza = receipt["estrazione_grezza"]["json"]
    assert (grezza["catena"], grezza["data"], grezza["ora"], grezza["totale"]) == (
        "lidl",
        "2026-11-02",
        "09:12",
        "10.09",
    )
    righe = await _righe(fabbrica, "SELECT stato FROM receipt_line")
    assert [r["stato"] for r in righe] == ["auto"] * 5


async def test_correggendo_il_prezzo_di_una_riga_quella_e_rivisto_le_altre_auto(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)

    _scrivi(user, "riga-2-prezzo", "2,41")
    user.find(marker="conferma").click()

    await user.should_see(CONFERMATO, retries=ATTESA)
    righe = await _righe(fabbrica, "SELECT testo_grezzo, prezzo, stato FROM receipt_line")
    stati = {r["testo_grezzo"]: (r["prezzo"], r["stato"]) for r in righe}
    assert stati.pop("BANANE") == (Decimal("2.41"), "rivisto")
    assert {stato for _, stato in stati.values()} == {"auto"}


async def test_riga_aggiunta_rivisto_riga_tolta_assente_le_successive_restano_auto(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)

    user.find(marker="togli-riga-2").click()  # BANANE, in mezzo
    await user.should_not_see("BANANE")
    user.find(marker="aggiungi-riga").click()
    await user.should_see(marker="riga-5-testo")
    _scrivi(user, "riga-5-testo", "PANE")
    _scrivi(user, "riga-5-quantita", "1")
    _scrivi(user, "riga-5-prezzo", "1,20")
    user.find(marker="conferma").click()

    await user.should_see(CONFERMATO, retries=ATTESA)
    righe = await _righe(fabbrica, "SELECT testo_grezzo, stato FROM receipt_line")
    assert {r["testo_grezzo"]: r["stato"] for r in righe} == {
        "LATTE PS UHT 1L": "auto",
        "PASTA SPAGHETTI 500G": "auto",
        "VUOTO A RENDERE": "auto",
        "YOGURT BIANCO 2X125G": "auto",
        "PANE": "rivisto",
    }


async def test_sconti_di_scontrino_corretti_aggiunti_e_tolti_finiscono_nel_receipt(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)

    _scrivi(user, "sconto-1-importo", "0,70")
    user.find(marker="aggiungi-sconto").click()
    await user.should_see(marker="sconto-2-descrizione")
    _scrivi(user, "sconto-2-descrizione", "BUONO DUE")
    _scrivi(user, "sconto-2-importo", "1")
    user.find(marker="aggiungi-sconto").click()
    await user.should_see(marker="togli-sconto-3")
    user.find(marker="togli-sconto-3").click()
    await user.should_not_see(marker="togli-sconto-3")
    user.find(marker="conferma").click()

    await user.should_see(CONFERMATO, retries=ATTESA)
    (receipt,) = await _righe(fabbrica, "SELECT sconti_scontrino FROM receipt")
    assert receipt["sconti_scontrino"] == [
        {"descrizione": "BUONO SCONTO ESEMPIO", "importo": "0.70"},
        {"descrizione": "BUONO DUE", "importo": "1"},
    ]


async def test_togliendo_l_unico_sconto_di_scontrino_il_receipt_non_ne_ha(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)

    user.find(marker="togli-sconto-1").click()
    await user.should_not_see(marker="bozza-sconto")
    _scrivi(user, "campo-totale", "10,59")  # senza il buono la somma torna così
    user.find(marker="conferma").click()

    await user.should_see(CONFERMATO, retries=ATTESA)
    (receipt,) = await _righe(fabbrica, "SELECT sconti_scontrino FROM receipt")
    assert receipt["sconti_scontrino"] == []


async def test_la_discrepanza_mostrata_cambia_a_ogni_modifica_senza_ricaricare(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)
    await user.should_not_see(marker="bozza-discrepanza")

    _scrivi(user, "riga-1-prezzo", "3,58")
    await user.should_see("Discrepanza di +1,00 €")
    await user.should_see(marker="avviso-conferma")

    _scrivi(user, "riga-2-sconto", "1,31")
    await user.should_not_see(marker="bozza-discrepanza")

    _scrivi(user, "campo-totale", "10,00")
    await user.should_see("Discrepanza di +0,09 €")

    _scrivi(user, "sconto-1-importo", "0,59")
    await user.should_not_see(marker="bozza-discrepanza")
    await user.should_not_see(marker="avviso-conferma")


async def test_senza_data_il_campo_e_vuoto_e_la_conferma_aspetta_la_data(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(user, fabbrica, storage, {**_json(), "data": None})
    assert _campo(user, "campo-data").value == ""  # type: ignore[attr-defined]
    await user.should_see("Data: mancante")

    user.find(marker="conferma").click()

    await user.should_see("Per confermare servono data e ora: manca la data.", retries=ATTESA)
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    assert (await _risultato(fabbrica, job_id))["esito"] == "da_confermare"

    _scrivi(user, "campo-data", "2026-11-02")
    await user.should_see("Data: 02/11/2026")
    user.find(marker="conferma").click()

    await user.should_see(CONFERMATO, retries=ATTESA)
    (receipt,) = await _righe(fabbrica, "SELECT data_ora FROM receipt")
    assert receipt["data_ora"] == datetime(2026, 11, 2, 9, 12)


@pytest.mark.parametrize(
    ("marker", "valore", "campo"),
    [
        ("riga-3-quantita", "0", "riga 3, quantità"),
        ("campo-data", "2099-01-01", "data"),
        ("riga-1-prezzo", "600", "riga 1, prezzo"),
    ],
    ids=["quantità zero", "data futura", "prezzo fuori dai limiti"],
)
async def test_un_valore_assurdo_blocca_la_conferma_e_nomina_il_campo(
    user: User,
    fabbrica: Fabbrica,
    storage: StorageFinto,
    marker: str,
    valore: str,
    campo: str,
) -> None:
    job_id = await _bozza(user, fabbrica, storage)
    prima = await _risultato(fabbrica, job_id)

    _scrivi(user, marker, valore)
    user.find(marker="conferma").click()

    await user.should_see(f"Da correggere prima di confermare: {campo}.", retries=ATTESA)
    await vista_completa(user)
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
    assert await _risultato(fabbrica, job_id) == prima
    assert f"{UID}/{job_id}" in storage.oggetti


async def test_un_campo_svuotato_e_mancante(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _bozza(user, fabbrica, storage)

    user.find(marker="riga-4-testo").clear()
    user.find(marker="campo-totale").clear()
    await user.should_see("Totale: mancante")
    user.find(marker="conferma").click()

    await user.should_see(
        "Da correggere prima di confermare: totale; riga 4, testo.", retries=ATTESA
    )
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []


async def test_prima_della_conferma_il_risultato_del_job_non_cambia(
    user: User, fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    job_id = await _bozza(user, fabbrica, storage)
    prima = await _risultato(fabbrica, job_id)

    _scrivi(user, "campo-catena", "coop")
    _scrivi(user, "campo-totale", "99")
    _scrivi(user, "riga-1-prezzo", "9,99")
    user.find(marker="togli-riga-2").click()
    user.find(marker="aggiungi-riga").click()
    user.find(marker="togli-sconto-1").click()
    await user.should_see("Catena: Coop")

    assert await _risultato(fabbrica, job_id) == prima
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []
