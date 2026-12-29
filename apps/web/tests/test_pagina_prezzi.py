"""Pagina `/prezzi` senza Docker: login, stati e database giù, con la lettura sostituita."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from nicegui.testing import User
from spesometro_core import Catena
from spesometro_core.indice_prezzi import ProdottoComprato, RigaComprata, andamento_prezzi
from sqlalchemy.exc import OperationalError

PERCORSO = "/prezzi"
LETTURA = "spesometro_web.prezzi.pagina.andamento_dell_utente"
OGGI = date(2026, 11, 25)  # dall'orologio fisso di `nicegui_main.py`


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


def _righe(quanti: int, *, giorni_fa: int = 150, adesso: str = "1.10") -> list[RigaComprata]:
    return [
        RigaComprata(
            giorno=OGGI - timedelta(days=giorni),
            catena=Catena.LIDL,
            quantita=Decimal(1),
            prezzo=Decimal(prezzo),
            sconto=Decimal(0),
            prodotto=ProdottoComprato(
                product_id=uuid.uuid5(uuid.NAMESPACE_OID, str(i)),
                nome=f"prodotto {i}",
                a_peso=False,
                non_rivisto=i == 1,
                group_id=uuid.uuid5(uuid.NAMESPACE_OID, f"g{i}"),
                nome_gruppo=f"gruppo {i}",
                categoria="frutta" if i == 0 else None,
            ),
        )
        for i in range(quanti)
        for giorni, prezzo in ((giorni_fa, "1.00"), (2, adesso))
    ]


async def _apri(user: User, monkeypatch: pytest.MonkeyPatch, righe: list[RigaComprata]) -> None:
    await _entra(user)

    async def lettura(*args: Any, user_id: uuid.UUID, oggi: date) -> object:
        return andamento_prezzi(righe, oggi=oggi)

    # Per nome: NiceGUI toglie i moduli delle pagine da `sys.modules` dopo ogni test.
    monkeypatch.setattr(LETTURA, lettura)
    await user.open(PERCORSO)
    await user.should_see(marker="come-si-calcola")


async def test_senza_sessione_si_va_al_login(user: User) -> None:
    await user.open(PERCORSO)

    await user.should_see(marker="accedi")


async def test_con_abbastanza_dati_percentuale_euro_e_registro(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _apri(user, monkeypatch, _righe(6))

    await user.should_see("I tuoi prezzi: circa +10% in 3 mesi")
    for marker in (
        "grafico",
        "paniere",
        "senza-stagione",
        "periodi",
        "copertura",
        "prezzi",
        "non-rivisto",
    ):
        await user.should_see(marker=marker)
    await user.should_see("Lidl · 1,00 → 1,10 €/pezzo")
    await user.should_not_see(marker="sotto-soglia")
    await user.should_not_see(marker="da-controllare")


async def test_sotto_soglia_i_confronti_senza_percentuale(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _apri(user, monkeypatch, _righe(3))

    await user.should_see(marker="sotto-soglia")
    await user.should_see(marker="prezzi")
    await user.should_see(marker="grafico")
    await user.should_see("3 aumentate")
    await user.should_not_see(marker="paniere")


async def test_con_due_voci_niente_grafico(user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    await _apri(user, monkeypatch, _righe(2))

    await user.should_see(marker="prezzi")
    await user.should_not_see(marker="grafico")


async def test_un_prezzo_raddoppiato_si_vede_a_parte(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _apri(user, monkeypatch, _righe(1, adesso="2.50"))

    await user.should_see(marker="da-controllare")
    await user.should_not_see(marker="nessun-confronto")


@pytest.mark.parametrize(
    ("righe", "marker"), [(_righe(3, giorni_fa=30), "storico-corto"), ([], "prezzi-vuoto")]
)
async def test_senza_un_confronto_possibile(
    user: User, monkeypatch: pytest.MonkeyPatch, righe: list[RigaComprata], marker: str
) -> None:
    await _apri(user, monkeypatch, righe)

    await user.should_see(marker=marker)
    await user.should_not_see(marker="prezzi")
    await user.should_not_see(marker="grafico")


async def test_col_database_giu_un_messaggio(user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    await _entra(user)

    async def database_giu(*args: Any, **kwargs: Any) -> object:
        raise OperationalError("SELECT", {}, OSError("LATTE"))

    monkeypatch.setattr(LETTURA, database_giu)
    await user.open(PERCORSO)

    await user.should_see(marker="prezzi-non-disponibile")
    await user.should_see(marker="link-prezzi")
