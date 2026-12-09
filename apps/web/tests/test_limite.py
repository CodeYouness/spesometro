"""Limite dei tentativi: chiavi con finestra interamente scaduta non restano in memoria;
coppia indirizzo+email (5) e solo indirizzo (30) contano separatamente."""

from datetime import UTC, datetime, timedelta

from spesometro_web.limite import FINESTRA, MAX_PER_INDIRIZZO, LimiteTentativi

T0 = datetime(2026, 11, 25, tzinfo=UTC)


def test_gli_indirizzi_scaduti_e_mai_tornati_vengono_eliminati() -> None:
    limite = LimiteTentativi()
    limite.registra_fallito("1.1.1.1", "a@b.it", T0)

    limite.registra_fallito("2.2.2.2", "a@b.it", T0 + FINESTRA)

    assert limite.indirizzi_tracciati() == {"2.2.2.2"}
    assert limite.coppie_tracciate() == {("2.2.2.2", "a@b.it")}


def test_gli_indirizzi_con_tentativi_ancora_in_finestra_restano() -> None:
    limite = LimiteTentativi()
    limite.registra_fallito("1.1.1.1", "a@b.it", T0)

    limite.registra_fallito("2.2.2.2", "a@b.it", T0 + FINESTRA - timedelta(seconds=1))

    assert limite.indirizzi_tracciati() == {"1.1.1.1", "2.2.2.2"}


def test_azzera_tocca_solo_la_coppia() -> None:
    limite = LimiteTentativi()
    for i in range(MAX_PER_INDIRIZZO - 1):
        limite.registra_fallito("1.1.1.1", f"u{i}@b.it", T0)
    limite.registra_fallito("1.1.1.1", "a@b.it", T0)

    limite.azzera("1.1.1.1", "a@b.it")

    assert limite.bloccato("1.1.1.1", "nuova@b.it", T0)
    assert ("1.1.1.1", "a@b.it") not in limite.coppie_tracciate()
