"""Contatori del matching in home e «riprova», logica pura (in CI, senza database) (ticket 18)."""

import uuid
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal

import pytest
from nicegui import app, ui
from nicegui.testing import User
from spesometro_core.guardrail import Motivo, Rifiutato

# Il modulo, non i nomi: pytest raccoglierebbe `testo_*` come test.
from spesometro_web.matching import riprova


def test_i_contatori_dicono_il_numero_con_singolare_e_plurale() -> None:
    assert riprova.testo_righe_da_abbinare(0) == "Nessuna riga da abbinare"
    assert riprova.testo_righe_da_abbinare(1) == "1 riga da abbinare"
    assert riprova.testo_righe_da_abbinare(12) == "12 righe da abbinare"
    assert riprova.testo_elementi_in_revisione(0) == "Nessun elemento in revisione"
    assert riprova.testo_elementi_in_revisione(1) == "1 elemento in revisione"
    assert riprova.testo_elementi_in_revisione(8) == "8 elementi in revisione"


def _scontrino(
    righe: int = 3, *, in_corso: bool = False, fallito: bool = False
) -> riprova.ScontrinoConRigheDaAbbinare:
    return riprova.ScontrinoConRigheDaAbbinare(
        receipt_id=uuid.UUID(int=1),
        catena="lidl",
        data_ora=datetime(2026, 11, 24, 18, 5),
        righe_da_abbinare=righe,
        matching_in_corso=in_corso,
        ultimo_matching_fallito=fallito,
    )


def test_riprova_offerta_con_righe_da_abbinare_e_nessun_matching_in_corso() -> None:
    assert riprova.offri_riprova(_scontrino()) is True
    assert riprova.offri_riprova(_scontrino(in_corso=True)) is False
    assert riprova.offri_riprova(_scontrino(0)) is False


def test_il_fallimento_si_segnala_solo_se_l_ultimo_matching_e_fallito_e_nessuno_e_in_corso() -> (
    None
):
    assert riprova.segnala_fallito(_scontrino(fallito=True)) is True
    assert riprova.segnala_fallito(_scontrino()) is False
    assert riprova.segnala_fallito(_scontrino(fallito=True, in_corso=True)) is False
    assert riprova.segnala_fallito(_scontrino(0, fallito=True)) is False


@pytest.mark.parametrize(
    ("trovato", "in_corso", "righe", "atteso"),
    [
        (True, False, 2, riprova.EsitoRiprova.ACCODATO),
        (True, True, 2, riprova.EsitoRiprova.GIA_IN_CORSO),
        (True, False, 0, riprova.EsitoRiprova.NIENTE_DA_ABBINARE),
        (True, True, 0, riprova.EsitoRiprova.GIA_IN_CORSO),
        (False, False, 0, riprova.EsitoRiprova.NON_TROVATO),
    ],
)
def test_esito_della_riprova(
    trovato: bool, in_corso: bool, righe: int, atteso: riprova.EsitoRiprova
) -> None:
    assert (
        riprova.esito_riprova(trovato=trovato, matching_in_corso=in_corso, righe_da_abbinare=righe)
        is atteso
    )


def test_lo_scontrino_si_riconosce_da_catena_data_e_righe_da_abbinare() -> None:
    assert riprova.testo_scontrino(_scontrino(1)) == "Lidl, 24/11/2026 18:05: 1 riga da abbinare"


def test_ogni_esito_della_riprova_ha_il_suo_messaggio() -> None:
    messaggi = {riprova.messaggio_riprova(esito) for esito in riprova.EsitoRiprova}

    assert len(messaggi) == len(riprova.EsitoRiprova)
    assert riprova.messaggio_riprova(riprova.EsitoRiprova.ACCODATO) == (
        "Abbinamento rimesso in coda."
    )


def test_un_rifiuto_dei_guardrail_ha_il_messaggio_del_limite() -> None:
    rifiuto = Rifiutato(Motivo.TETTO_UTENTE, Decimal("1"), 1, limite=Decimal(1))

    assert riprova.messaggio_riprova(rifiuto) == (
        "Hai raggiunto il limite di spesa di oggi (1,00 $). Riprova domani."
    )


# --- Home con una lettura finta (senza database) ------------------------------------------


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def _due_scontrini(user_id: uuid.UUID) -> riprova.StatoMatchingHome:
    return riprova.StatoMatchingHome(
        elementi_in_revisione=8,
        scontrini=(
            _scontrino(3, fallito=True),
            riprova.ScontrinoConRigheDaAbbinare(
                receipt_id=uuid.UUID(int=2),
                catena="coop",
                data_ora=datetime(2026, 11, 20, 9, 30),
                righe_da_abbinare=2,
                matching_in_corso=True,
                ultimo_matching_fallito=False,
            ),
        ),
    )


@pytest.fixture
def user_con_lettura_finta(user_con_lettura: None, user: User) -> User:
    return user


@pytest.fixture
def user_con_lettura(request: pytest.FixtureRequest) -> Iterator[None]:
    app.state.matching_home_di_test = request.param
    yield
    del app.state.matching_home_di_test


@pytest.mark.parametrize("user_con_lettura", [_due_scontrini], indirect=True)
async def test_la_home_mostra_i_contatori_gli_scontrini_e_la_riprova_dove_serve(
    user_con_lettura_finta: User,
) -> None:
    user = user_con_lettura_finta
    await _entra(user)

    await user.should_see(content="5 righe da abbinare", marker="righe-da-abbinare")
    await user.should_see(content="8 elementi in revisione", marker="elementi-in-revisione")
    (link,) = user.find(marker="elementi-in-revisione").elements
    assert isinstance(link, ui.link)
    assert link.props["href"] == "/revisione"
    await user.should_see("Lidl, 24/11/2026 18:05: 3 righe da abbinare")
    await user.should_see("Coop, 20/11/2026 09:30: 2 righe da abbinare")
    # Riprova solo dove nessun matching è in corso.
    await user.should_see(marker=f"riprova-{uuid.UUID(int=1)}")
    await user.should_not_see(marker=f"riprova-{uuid.UUID(int=2)}")
    await user.should_see(marker=f"matching-in-corso-{uuid.UUID(int=2)}")
    # L'app dice che è un suo guasto, solo sullo scontrino fallito.
    await user.should_see(
        content=riprova.TESTO_MATCHING_FALLITO, marker=f"matching-fallito-{uuid.UUID(int=1)}"
    )
    await user.should_not_see(marker=f"matching-fallito-{uuid.UUID(int=2)}")


async def test_senza_righe_ne_elementi_la_home_mostra_zero(user: User) -> None:
    await _entra(user)

    await user.should_see(content="Nessuna riga da abbinare", marker="righe-da-abbinare")
    await user.should_see(content="Nessun elemento in revisione", marker="elementi-in-revisione")
    await user.should_not_see(marker="scontrino-da-abbinare")


async def _matching_illeggibile(user_id: uuid.UUID) -> riprova.StatoMatchingHome:
    # Il pooler non risponde; il messaggio porta dati che non devono finire nei log.
    raise ConnectionRefusedError("LATTE PS UHT 1L 2,58")


@pytest.mark.parametrize("user_con_lettura", [_matching_illeggibile], indirect=True)
async def test_col_database_giu_la_home_si_apre_senza_contatori(
    user_con_lettura_finta: User, caplog: pytest.LogCaptureFixture
) -> None:
    user = user_con_lettura_finta
    await _entra(user)

    await user.should_see(marker="esci")
    await user.should_see(marker="link-caricamento")
    await user.should_not_see(marker="matching-home")
    assert "ConnectionRefusedError" in caplog.text
    assert "LATTE" not in caplog.text
