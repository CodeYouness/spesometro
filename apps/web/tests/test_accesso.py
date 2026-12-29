"""Funzione di accesso: Supabase Auth finto con httpx2-pytest, nessuna rete."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from spesometro_web.accesso import Aspetta, ProviderAccesso, accedi
from spesometro_web.esiti import (
    CredenzialiErrate,
    Riuscito,
    ServizioNonDisponibile,
    TentativoInCorso,
    TroppiTentativi,
)
from spesometro_web.limite import LimiteTentativi
from spesometro_web.supabase_auth import ClienteSupabaseAuth, Identita
from sqlalchemy.exc import OperationalError

URL = "https://prog.supabase.co/auth/v1/token?grant_type=password"
UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
RISPOSTA_OK = {
    "access_token": "AT-segreto",
    "refresh_token": "RT-segreto",
    "token_type": "bearer",
    "user": {"id": str(UID), "email": "a@b.it", "role": "authenticated"},
}


class Ammessi:
    def __init__(self, *ammessi: uuid.UUID) -> None:
        self.ammessi = set(ammessi)
        self.chiamate = 0

    async def __call__(self, user_id: uuid.UUID) -> bool:
        self.chiamate += 1
        return user_id in self.ammessi


class Orologio:
    def __init__(self) -> None:
        self.adesso = datetime(2026, 11, 25, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.adesso

    def avanza(self, **delta: float) -> None:
        self.adesso += timedelta(**delta)


async def _mai(secondi: float) -> None:
    raise AssertionError(f"attesa di {secondi} s non prevista")


def _accedi(
    ammesso: Ammessi,
    email: str = "a@b.it",
    password: str = "pw",
    *,
    indirizzo: str = "127.0.0.1",
    limite: LimiteTentativi | None = None,
    orologio: Orologio | None = None,
    supabase: ProviderAccesso | None = None,
    aspetta: Aspetta = _mai,
):
    return accedi(
        email,
        password,
        indirizzo,
        supabase=supabase or ClienteSupabaseAuth("https://prog.supabase.co", "sb_publishable_x"),
        ammesso=ammesso,
        orologio=orologio or Orologio(),
        limite=limite or LimiteTentativi(),
        aspetta=aspetta,
    )


async def test_credenziali_valide_danno_user_id_ed_email(httpx2_mock) -> None:
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)

    esito = await _accedi(Ammessi(UID))

    assert esito == Riuscito(user_id=UID, email="a@b.it")
    richiesta = httpx2_mock.get_request()
    assert richiesta.headers["apikey"] == "sb_publishable_x"
    assert richiesta.content == b'{"email":"a@b.it","password":"pw"}'


async def test_i_token_non_compaiono_nell_esito(httpx2_mock) -> None:
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)

    esito = await _accedi(Ammessi(UID))

    testo = repr(esito) + str(vars(esito))
    assert "segreto" not in testo


@pytest.mark.parametrize("stato", [400, 401, 422])
async def test_4xx_vale_credenziali_errate(httpx2_mock, stato: int) -> None:
    httpx2_mock.add_response(method="POST", url=URL, status_code=stato, json={"msg": "no"})

    assert await _accedi(Ammessi(UID)) == CredenzialiErrate()


@pytest.mark.parametrize("stato", [429, 500, 503])
async def test_429_e_5xx_valgono_servizio_non_disponibile(httpx2_mock, stato: int) -> None:
    httpx2_mock.add_response(method="POST", url=URL, status_code=stato, json={})

    assert await _accedi(Ammessi(UID)) == ServizioNonDisponibile()


@pytest.mark.parametrize(
    "errore", [httpx2.ReadTimeout("t"), httpx2.ConnectError("c")], ids=["timeout", "rete"]
)
async def test_timeout_ed_errore_di_rete_valgono_servizio_non_disponibile(
    httpx2_mock, errore: Exception
) -> None:
    httpx2_mock.add_exception(errore)

    assert await _accedi(Ammessi(UID)) == ServizioNonDisponibile()


@pytest.mark.parametrize(
    "corpo", [{}, {"user": {"id": str(UID)}}, {"user": {"id": "x", "email": "e"}}]
)
async def test_risposta_200_anomala_vale_servizio_non_disponibile(httpx2_mock, corpo) -> None:
    httpx2_mock.add_response(method="POST", url=URL, json=corpo)

    assert await _accedi(Ammessi(UID)) == ServizioNonDisponibile()


async def test_account_senza_user_vale_credenziali_errate(httpx2_mock) -> None:
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)

    assert await _accedi(Ammessi()) == CredenzialiErrate()


@pytest.mark.parametrize(("email", "password"), [("", "pw"), ("a@b.it", ""), ("", "")])
async def test_input_vuoti_sono_credenziali_errate_senza_chiamate(
    httpx2_mock, email: str, password: str
) -> None:
    ammesso = Ammessi(UID)

    assert await _accedi(ammesso, email, password) == CredenzialiErrate()
    assert not httpx2_mock.get_requests()
    assert ammesso.chiamate == 0


async def test_il_servizio_non_disponibile_non_verifica_l_ammissione(httpx2_mock) -> None:
    httpx2_mock.add_response(method="POST", url=URL, status_code=500)
    ammesso = Ammessi(UID)

    await _accedi(ammesso)

    assert ammesso.chiamate == 0


async def _falliti(httpx2_mock, n: int, **kw) -> None:
    for _ in range(n):
        httpx2_mock.add_response(method="POST", url=URL, status_code=400, json={})
    for _ in range(n):
        assert await _accedi(Ammessi(UID), **kw) == CredenzialiErrate()


async def test_il_sesto_tentativo_e_fermato_senza_chiamare_supabase(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 5, limite=limite, orologio=orologio)

    esito = await _accedi(Ammessi(UID), limite=limite, orologio=orologio)

    assert esito == TroppiTentativi()
    assert len(httpx2_mock.get_requests()) == 5


async def test_il_blocco_vale_anche_con_credenziali_giuste(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 5, limite=limite, orologio=orologio)
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK, is_optional=True)

    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == TroppiTentativi()


async def test_la_finestra_scorre_dopo_15_minuti(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 5, limite=limite, orologio=orologio)

    orologio.avanza(minutes=14, seconds=59)
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == TroppiTentativi()

    orologio.avanza(seconds=1)
    httpx2_mock.add_response(method="POST", url=URL, status_code=400, json={})
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == CredenzialiErrate()


async def test_la_finestra_e_mobile_scadono_i_singoli_tentativi(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 3, limite=limite, orologio=orologio)
    orologio.avanza(minutes=10)
    await _falliti(httpx2_mock, 2, limite=limite, orologio=orologio)

    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == TroppiTentativi()
    orologio.avanza(minutes=5)  # i primi 3 escono dalla finestra, restano 2
    httpx2_mock.add_response(method="POST", url=URL, status_code=400, json={})
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == CredenzialiErrate()


async def test_un_accesso_riuscito_azzera_il_conteggio(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 4, limite=limite, orologio=orologio)
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == Riuscito(UID, "a@b.it")

    await _falliti(httpx2_mock, 5, limite=limite, orologio=orologio)
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == TroppiTentativi()


async def test_l_utente_non_ammesso_conta_come_fallito(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    for _ in range(5):
        httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)
        assert await _accedi(Ammessi(), limite=limite, orologio=orologio) == CredenzialiErrate()

    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == TroppiTentativi()


class AmmessoInErrore:
    def __init__(self, errore: BaseException) -> None:
        self.errore = errore

    async def __call__(self, user_id: uuid.UUID) -> bool:
        raise self.errore


@pytest.mark.parametrize(
    "errore",
    [OperationalError("SELECT 1", {}, OSError("giu")), ConnectionRefusedError("no")],
    ids=["sqlalchemy", "oserror"],
)
async def test_errore_del_database_vale_servizio_non_disponibile_e_non_conta(
    httpx2_mock, errore: BaseException
) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    for _ in range(10):
        httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)
        esito = await _accedi(AmmessoInErrore(errore), limite=limite, orologio=orologio)
        assert esito == ServizioNonDisponibile()

    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == Riuscito(UID, "a@b.it")


async def test_un_errore_imprevisto_non_viene_inghiottito(httpx2_mock) -> None:
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)

    with pytest.raises(ZeroDivisionError):
        await _accedi(AmmessoInErrore(ZeroDivisionError()))


async def test_il_servizio_non_disponibile_non_conta(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    for _ in range(10):
        httpx2_mock.add_response(method="POST", url=URL, status_code=503)
        assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == (
            ServizioNonDisponibile()
        )


async def test_ogni_indirizzo_ha_il_suo_conteggio(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 5, limite=limite, orologio=orologio, indirizzo="1.1.1.1")

    httpx2_mock.add_response(method="POST", url=URL, status_code=400, json={})
    esito = await _accedi(Ammessi(UID), limite=limite, orologio=orologio, indirizzo="2.2.2.2")

    assert esito == CredenzialiErrate()


async def test_il_blocco_vale_anche_per_input_vuoti(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti(httpx2_mock, 5, limite=limite, orologio=orologio)

    # La chiave è indirizzo + email: con l'email della coppia bloccata, password vuota.
    assert await _accedi(Ammessi(UID), "a@b.it", "", limite=limite, orologio=orologio) == (
        TroppiTentativi()
    )


async def _falliti_con(httpx2_mock, email: str, n: int, **kw) -> None:
    for _ in range(n):
        httpx2_mock.add_response(method="POST", url=URL, status_code=400, json={})
        assert await _accedi(Ammessi(UID), email, **kw) == CredenzialiErrate()


async def test_due_email_dallo_stesso_indirizzo_non_si_bloccano_a_vicenda(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti_con(httpx2_mock, "uno@b.it", 5, limite=limite, orologio=orologio)

    assert await _accedi(Ammessi(UID), "uno@b.it", limite=limite, orologio=orologio) == (
        TroppiTentativi()
    )
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)
    esito = await _accedi(Ammessi(UID), "a@b.it", limite=limite, orologio=orologio)
    assert esito == Riuscito(UID, "a@b.it")


async def test_l_email_e_normalizzata_nella_chiave(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    await _falliti_con(httpx2_mock, " A@B.it ", 3, limite=limite, orologio=orologio)
    await _falliti_con(httpx2_mock, "a@b.IT", 2, limite=limite, orologio=orologio)

    assert await _accedi(Ammessi(UID), "a@b.it", limite=limite, orologio=orologio) == (
        TroppiTentativi()
    )


async def test_trenta_errori_dallo_stesso_indirizzo_bloccano_ogni_email(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    for i in range(30):
        await _falliti_con(httpx2_mock, f"u{i}@b.it", 1, limite=limite, orologio=orologio)

    esito = await _accedi(Ammessi(UID), "nuova@b.it", limite=limite, orologio=orologio)

    assert esito == TroppiTentativi()
    httpx2_mock.add_response(method="POST", url=URL, status_code=400, json={})
    altro = await _accedi(
        Ammessi(UID), "nuova@b.it", limite=limite, orologio=orologio, indirizzo="9.9.9.9"
    )
    assert altro == CredenzialiErrate()


async def test_l_accesso_riuscito_non_azzera_il_tetto_per_indirizzo(httpx2_mock) -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    for i in range(29):
        await _falliti_con(httpx2_mock, f"u{i}@b.it", 1, limite=limite, orologio=orologio)
    httpx2_mock.add_response(method="POST", url=URL, json=RISPOSTA_OK)
    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == Riuscito(UID, "a@b.it")

    await _falliti_con(httpx2_mock, "altra@b.it", 1, limite=limite, orologio=orologio)

    assert await _accedi(Ammessi(UID), "terza@b.it", limite=limite, orologio=orologio) == (
        TroppiTentativi()
    )


class SupabaseInAttesa:
    """Risponde solo a `via_libera`: i tentativi restano tutti in corso insieme."""

    def __init__(self, risposta: Identita | CredenzialiErrate | None = None) -> None:
        self.via_libera = asyncio.Event()
        self.chiamate: list[str] = []
        self.risposta = risposta or CredenzialiErrate()

    async def accedi_con_password(self, email: str, password: str) -> Identita | CredenzialiErrate:
        self.chiamate.append(email)
        await self.via_libera.wait()
        return self.risposta


async def _fermi(n: int) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


async def test_venti_tentativi_insieme_contano_venti_prima_della_risposta() -> None:
    limite, orologio, supabase = LimiteTentativi(), Orologio(), SupabaseInAttesa()
    insieme = [
        asyncio.create_task(
            _accedi(Ammessi(UID), f"u{i}@b.it", limite=limite, orologio=orologio, supabase=supabase)
        )
        for i in range(20)
    ]
    await _fermi(3)

    assert len(supabase.chiamate) == 20
    assert limite._indirizzi.quanti("127.0.0.1", orologio()) == 20
    supabase.via_libera.set()
    assert await asyncio.gather(*insieme) == [CredenzialiErrate()] * 20
    assert limite._indirizzi.quanti("127.0.0.1", orologio()) == 20


async def test_quaranta_tentativi_insieme_si_fermano_al_tetto_dell_indirizzo() -> None:
    limite, orologio, supabase = LimiteTentativi(), Orologio(), SupabaseInAttesa()
    supabase.via_libera.set()

    esiti = await asyncio.gather(
        *(
            _accedi(Ammessi(UID), f"u{i}@b.it", limite=limite, orologio=orologio, supabase=supabase)
            for i in range(40)
        )
    )

    assert esiti == [CredenzialiErrate()] * 30 + [TroppiTentativi()] * 10
    assert len(supabase.chiamate) == 30


async def test_venti_tentativi_insieme_sulla_stessa_email_ne_provano_uno() -> None:
    limite, orologio, supabase = LimiteTentativi(), Orologio(), SupabaseInAttesa()

    async def prova(i: int) -> object:
        return await _accedi(
            Ammessi(UID),
            limite=limite,
            orologio=orologio,
            supabase=supabase,
            indirizzo=f"indirizzo-{i}",
        )

    insieme = [asyncio.create_task(prova(i)) for i in range(20)]
    await _fermi(3)
    assert [t.result() for t in insieme if t.done()] == [TentativoInCorso()] * 19

    supabase.via_libera.set()
    assert await insieme[0] == CredenzialiErrate()
    assert supabase.chiamate == ["a@b.it"]
    assert await prova(20) == CredenzialiErrate()  # finito il primo, si può riprovare


async def test_un_tentativo_annullato_resta_contato_e_libera_l_email() -> None:
    limite, orologio, supabase = LimiteTentativi(), Orologio(), SupabaseInAttesa()
    for _ in range(5):
        tentativo = asyncio.create_task(
            _accedi(Ammessi(UID), limite=limite, orologio=orologio, supabase=supabase)
        )
        await _fermi(3)
        tentativo.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tentativo

    assert await _accedi(Ammessi(UID), limite=limite, orologio=orologio) == TroppiTentativi()


async def test_dopo_dieci_errori_ogni_tentativo_per_quell_email_aspetta_sempre_di_piu() -> None:
    limite, orologio = LimiteTentativi(), Orologio()
    supabase = SupabaseInAttesa()
    supabase.via_libera.set()
    attese: list[float] = []

    async def aspetta(secondi: float) -> None:
        assert len(supabase.chiamate) == prima  # si aspetta prima di provare
        attese.append(secondi)

    for i in range(14):
        prima = len(supabase.chiamate)
        esito = await _accedi(
            Ammessi(UID),
            limite=limite,
            orologio=orologio,
            supabase=supabase,
            aspetta=aspetta,
            indirizzo=f"indirizzo-{i}",
        )
        assert esito == CredenzialiErrate()
    assert attese == [5, 15, 60, 60]

    prima = len(supabase.chiamate)
    supabase.risposta = Identita(UID, "a@b.it")
    for _ in range(2):  # la password giusta entra dopo l'attesa, e azzera
        esito = await _accedi(
            Ammessi(UID), limite=limite, orologio=orologio, supabase=supabase, aspetta=aspetta
        )
        assert esito == Riuscito(UID, "a@b.it")
    assert attese == [5, 15, 60, 60, 60]
