"""Pagina `/preferenze` (ticket 07 di lista-ottimizzata): utente di test di NiceGUI e Postgres
usa e getta.

Oggi è il 25/11/2026, dall'orologio fisso di `nicegui_main.py`; l'utente è quello del login
finto (`UID`), col profilo creato dal `conftest.py`.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from nicegui.testing import User
from spesometro_core.guardrail import MESSAGGIO_SESSIONE_NON_VALIDA
from spesometro_db.models import Exclusion
from spesometro_db.models import User as Profilo
from sqlalchemy import delete, insert, select, update

from apps.web.tests.integration.aiuti_lista import (
    Fabbrica,
    acquisto,
    gruppo,
    prodotto,
    utente,
)

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")  # come in nicegui_main.py
PERCORSO = "/preferenze"


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente", retries=20)


def _campo(user: User, marker: str) -> Any:
    (campo,) = user.find(marker=marker).elements
    return campo


async def _profilo(fabbrica: Fabbrica, user_id: uuid.UUID) -> Profilo:
    async with fabbrica() as session:
        profilo = await session.get(Profilo, user_id)
    assert profilo is not None
    return profilo


async def _esclusioni(fabbrica: Fabbrica, user_id: uuid.UUID) -> list[tuple[str, str]]:
    async with fabbrica() as session:
        righe = await session.execute(
            select(Exclusion.attributo, Exclusion.tipo)
            .where(Exclusion.user_id == user_id)
            .order_by(Exclusion.attributo)
        )
    return [tuple(r) for r in righe]


async def _altro_utente(fabbrica: Fabbrica) -> uuid.UUID:
    """Un altro utente con preferenze ed esclusioni sue, che la pagina non deve toccare."""
    altro = await utente(fabbrica)
    async with fabbrica() as session, session.begin():
        await session.execute(
            update(Profilo)
            .where(Profilo.id == altro)
            .values(catena_abituale="eurospin", max_negozi=1, scorta_budget=Decimal("30"))
        )
        await session.execute(
            insert(Exclusion).values(user_id=altro, attributo="glutine", tipo="allergia")
        )
    return altro


async def test_mostra_i_valori_salvati_e_la_catena_dedotta(user: User, fabbrica: Fabbrica) -> None:
    gid = await gruppo(fabbrica, UID)
    pid = await prodotto(fabbrica, UID, gid)
    for giorno in (3, 10):
        await acquisto(fabbrica, UID, pid, date(2026, 11, giorno), catena="lidl")
    await acquisto(fabbrica, UID, pid, date(2026, 11, 20), catena="coop")
    await _entra(user)

    await user.open(PERCORSO)

    await user.should_see(marker="preferenze")
    await user.should_see("Dagli scontrini: Lidl")
    assert _campo(user, "catena-abituale").value == ""
    assert _campo(user, "catena-abituale").options[""] == "Dedotta dagli scontrini (Lidl)"
    assert _campo(user, "soglia").value == "5"
    assert _campo(user, "max-negozi").value == 2
    assert _campo(user, "sconto-minimo").value == "20"
    assert _campo(user, "budget").value == "15"
    assert _campo(user, "carte-fedelta").value == []


async def test_salva_valori_validi_senza_toccare_un_altro_utente(
    user: User, fabbrica: Fabbrica
) -> None:
    altro = await _altro_utente(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)

    _campo(user, "catena-abituale").value = "coop"
    _campo(user, "carte-fedelta").value = ["coop", "lidl"]
    _campo(user, "soglia").value = "7,50"
    _campo(user, "max-negozi").value = 3
    _campo(user, "sconto-minimo").value = "30"
    _campo(user, "budget").value = "0"
    user.find(marker="salva").click()

    await user.should_see("Preferenze salvate")
    profilo = await _profilo(fabbrica, UID)
    assert profilo.catena_abituale == "coop"
    assert profilo.carte_fedelta == ["lidl", "coop"]
    assert profilo.risparmio_minimo_per_negozio == Decimal("7.50")
    assert profilo.max_negozi == 3
    assert profilo.scorta_sconto_minimo == Decimal("0.30")
    assert profilo.scorta_budget == Decimal("0")
    altro_profilo = await _profilo(fabbrica, altro)
    assert (altro_profilo.catena_abituale, altro_profilo.max_negozi) == ("eurospin", 1)
    assert altro_profilo.scorta_budget == Decimal("30")

    # Riaperta, la pagina mostra quello che ha salvato; «dedotta» torna a valere con "".
    await user.open(PERCORSO)
    assert _campo(user, "catena-abituale").value == "coop"
    assert _campo(user, "soglia").value == "7,5"
    _campo(user, "catena-abituale").value = ""
    user.notify.messages.clear()  # l'avviso del primo salvataggio
    user.find(marker="salva").click()
    await user.should_see("Preferenze salvate")
    assert (await _profilo(fabbrica, UID)).catena_abituale is None


async def test_valori_non_validi_non_si_salvano(user: User, fabbrica: Fabbrica) -> None:
    await _entra(user)
    await user.open(PERCORSO)

    _campo(user, "soglia").value = "tanti"
    _campo(user, "max-negozi").value = None
    _campo(user, "sconto-minimo").value = "0"
    _campo(user, "budget").value = "-1"
    user.find(marker="salva").click()

    await user.should_see(marker="errore")
    assert len(user.find(marker="errore").elements) == 4
    await user.should_not_see("Preferenze salvate")
    profilo = await _profilo(fabbrica, UID)
    assert profilo.risparmio_minimo_per_negozio == Decimal("5")
    assert profilo.max_negozi == 2
    assert profilo.scorta_sconto_minimo == Decimal("0.20")
    assert profilo.scorta_budget == Decimal("15")


async def test_aggiungi_e_togli_un_esclusione(user: User, fabbrica: Fabbrica) -> None:
    altro = await _altro_utente(fabbrica)
    await _entra(user)
    await user.open(PERCORSO)
    await user.should_see(marker="nessuna-esclusione")

    _campo(user, "nuovo-attributo").value = "glutine"
    _campo(user, "nuovo-tipo").value = "dieta"
    user.find(marker="aggiungi-esclusione").click()

    await user.should_see(marker="esclusione-glutine")
    await user.should_see("Glutine · dieta")
    await user.should_not_see(marker="nessuna-esclusione")
    assert await _esclusioni(fabbrica, UID) == [("glutine", "dieta")]
    # Un attributo già escluso non si offre di nuovo.
    assert "glutine" not in _campo(user, "nuovo-attributo").options

    _campo(user, "nuovo-attributo").value = "lattosio"
    user.find(marker="aggiungi-esclusione").click()  # tipo predefinito: allergia
    await user.should_see(marker="esclusione-lattosio")
    assert await _esclusioni(fabbrica, UID) == [("glutine", "dieta"), ("lattosio", "allergia")]

    user.find(marker="togli-glutine").click()

    await user.should_not_see(marker="esclusione-glutine")
    await user.should_see(marker="esclusione-lattosio")
    assert await _esclusioni(fabbrica, UID) == [("lattosio", "allergia")]
    assert await _esclusioni(fabbrica, altro) == [("glutine", "allergia")]


async def test_aggiungi_senza_attributo_avvisa(user: User, fabbrica: Fabbrica) -> None:
    await _entra(user)
    await user.open(PERCORSO)

    user.find(marker="aggiungi-esclusione").click()

    await user.should_see("Scegli l'attributo e il tipo.")
    assert await _esclusioni(fabbrica, UID) == []


async def test_salvare_dopo_l_eliminazione_del_conto_non_ricrea_il_profilo(
    user: User, fabbrica: Fabbrica
) -> None:
    await _entra(user)
    await user.open(PERCORSO)
    async with fabbrica() as session, session.begin():
        await session.execute(delete(Profilo).where(Profilo.id == UID))

    user.find(marker="salva").click()

    await user.should_see(MESSAGGIO_SESSIONE_NON_VALIDA)
    await user.should_not_see("Preferenze salvate")
    async with fabbrica() as session:
        assert (await session.scalars(select(Profilo.id))).all() == []
