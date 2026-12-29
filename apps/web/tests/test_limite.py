"""Limite dei tentativi (S5-16): il posto si prende prima della verifica; coppia indirizzo+email
(5), solo indirizzo (30) e sola email (attesa dopo 10) contano separatamente."""

from datetime import UTC, datetime, timedelta

import pytest
from spesometro_web.limite import (
    FINESTRA,
    MASSIMO_IN_ATTESA,
    MAX_PER_INDIRIZZO,
    LimiteTentativi,
    Posto,
    Rifiuto,
)

T0 = datetime(2026, 11, 25, tzinfo=UTC)


def _prenota(limite: LimiteTentativi, indirizzo: str, email: str, adesso: datetime = T0) -> Posto:
    posto = limite.prenota(indirizzo, email, adesso)
    assert isinstance(posto, Posto)
    return posto


def _fallito(limite: LimiteTentativi, indirizzo: str, email: str, adesso: datetime = T0) -> Posto:
    posto = _prenota(limite, indirizzo, email, adesso)
    limite.concludi(posto)
    return posto


def test_gli_indirizzi_scaduti_e_mai_tornati_vengono_eliminati() -> None:
    limite = LimiteTentativi()
    _fallito(limite, "1.1.1.1", "a@b.it")

    _fallito(limite, "2.2.2.2", "a@b.it", T0 + FINESTRA)

    assert limite.indirizzi_tracciati() == {"2.2.2.2"}
    assert limite.coppie_tracciate() == {("2.2.2.2", "a@b.it")}


def test_gli_indirizzi_con_tentativi_ancora_in_finestra_restano() -> None:
    limite = LimiteTentativi()
    _fallito(limite, "1.1.1.1", "a@b.it")

    _fallito(limite, "2.2.2.2", "a@b.it", T0 + FINESTRA - timedelta(seconds=1))

    assert limite.indirizzi_tracciati() == {"1.1.1.1", "2.2.2.2"}


def test_le_chiavi_hanno_un_massimo() -> None:
    limite = LimiteTentativi(massimo_chiavi=3)
    for i in range(10):
        _fallito(limite, f"1.1.1.{i}", f"u{i}@b.it")

    assert limite.indirizzi_tracciati() == {"1.1.1.7", "1.1.1.8", "1.1.1.9"}
    assert len(limite.coppie_tracciate()) == 3


def test_un_accesso_riuscito_azzera_la_coppia_e_restituisce_un_posto_all_indirizzo() -> None:
    limite = LimiteTentativi()
    _fallito(limite, "1.1.1.1", "a@b.it", T0 - timedelta(minutes=1))
    for i in range(MAX_PER_INDIRIZZO - 1):
        _fallito(limite, "1.1.1.1", f"u{i}@b.it")
    assert limite.bloccato("1.1.1.1", "nuova@b.it", T0)

    dopo = T0 + FINESTRA - timedelta(minutes=1)  # il primo tentativo di `a` è appena uscito
    limite.riuscito(_prenota(limite, "1.1.1.1", "a@b.it", dopo))

    assert ("1.1.1.1", "a@b.it") not in limite.coppie_tracciate()
    assert not limite.bloccato("1.1.1.1", "nuova@b.it", dopo)
    _fallito(limite, "1.1.1.1", "nuova@b.it", dopo)
    assert limite.bloccato("1.1.1.1", "altra@b.it", dopo)


def test_un_solo_tentativo_in_corso_per_email_da_qualunque_indirizzo() -> None:
    limite = LimiteTentativi()
    primo = _prenota(limite, "1.1.1.1", "a@b.it")

    assert limite.prenota("2.2.2.2", " A@b.it ", T0) is Rifiuto.IN_CORSO
    assert limite.indirizzi_tracciati() == {"1.1.1.1"}  # chi non prova non conta

    limite.concludi(primo)
    _prenota(limite, "2.2.2.2", "a@b.it")


@pytest.mark.parametrize(
    ("errori", "attesa"), [(0, 0), (9, 0), (10, 5), (11, 15), (12, 60), (40, 60)]
)
def test_l_attesa_per_email_cresce_con_gli_errori(errori: int, attesa: float) -> None:
    limite = LimiteTentativi()
    for i in range(errori):
        _fallito(limite, f"indirizzo-{i}", "a@b.it")

    assert _prenota(limite, "nuovo", "a@b.it").attesa_s == attesa


def test_l_attesa_si_azzera_con_un_accesso_riuscito_e_dopo_15_minuti() -> None:
    limite = LimiteTentativi()
    for i in range(12):
        _fallito(limite, f"indirizzo-{i}", "a@b.it")
        _fallito(limite, f"indirizzo-{i}", "b@b.it")

    suo = _prenota(limite, "nuovo", "a@b.it")
    limite.riuscito(suo)
    limite.concludi(suo)

    assert _prenota(limite, "nuovo", "a@b.it").attesa_s == 0
    assert _prenota(limite, "nuovo", "b@b.it", T0 + FINESTRA).attesa_s == 0


def test_chi_aspetta_ha_un_tetto_comune() -> None:
    limite = LimiteTentativi()
    for e in range(MASSIMO_IN_ATTESA + 1):
        for i in range(10):
            _fallito(limite, f"indirizzo-{e}-{i}", f"u{e}@b.it")
    for e in range(MASSIMO_IN_ATTESA):
        assert _prenota(limite, f"nuovo-{e}", f"u{e}@b.it").attesa_s > 0

    assert limite.prenota("nuovo", f"u{MASSIMO_IN_ATTESA}@b.it", T0) is Rifiuto.IN_CORSO
    assert _prenota(limite, "nuovo", "senza-errori@b.it").attesa_s == 0


def test_chi_aspetta_non_occupa_l_email() -> None:
    limite = LimiteTentativi()
    for i in range(10):
        _fallito(limite, f"indirizzo-{i}", "a@b.it")
    in_attesa = _prenota(limite, "lontano", "a@b.it")
    assert in_attesa.attesa_s > 0

    suo = _prenota(limite, "casa", "a@b.it")  # anche lui aspetta, ma non viene respinto
    assert limite.inizia(suo)

    assert not limite.inizia(in_attesa)  # una verifica alla volta per email
    limite.concludi(in_attesa)
    limite.concludi(suo)
    assert limite.inizia(_prenota(limite, "casa", "a@b.it"))


def test_senza_un_indirizzo_riconosciuto_non_ci_sono_blocchi_per_indirizzo() -> None:
    limite = LimiteTentativi()
    for i in range(MAX_PER_INDIRIZZO + 5):
        _fallito(limite, "", f"u{i}@b.it")

    assert not limite.bloccato("", "nuova@b.it", T0)
    assert limite.indirizzi_tracciati() == set()
    assert limite.coppie_tracciate() == set()


def test_senza_indirizzo_resta_l_attesa_per_email() -> None:
    limite = LimiteTentativi()
    for _ in range(10):
        _fallito(limite, "", "a@b.it")

    assert _prenota(limite, "", "a@b.it").attesa_s > 0
