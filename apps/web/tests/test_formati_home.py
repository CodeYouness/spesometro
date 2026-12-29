"""La scheda «Mi confermi il formato?» in home, con lettura e scritture finte (S6-2)."""

import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from nicegui import app
from nicegui.testing import User
from spesometro_db.revisione import FormatoDaConfermare
from spesometro_web.revisione import formati_home
from spesometro_web.revisione.formati_home import (
    MESSAGGIO_NON_SALVATO,
    FormatiHome,
    FormatoCorretto,
)

ATTESA = 20
GRUPPO_IN_KG = "Il formato è in L, ma il gruppo è in kg."


def _formato(
    nome: str = "Latte UHT",
    marca: str | None = "Parmalat",
    quantita: str | None = "1.000",
    unita: str | None = "l",
    a_peso: bool = False,
) -> FormatoDaConfermare:
    numero = None if quantita is None else Decimal(quantita)
    return FormatoDaConfermare(uuid.uuid4(), nome, marca, a_peso, numero, unita, 1, False)


@pytest.mark.parametrize(
    ("formato", "testo"),
    [
        (_formato(), "Latte UHT Parmalat: una confezione è 1 l?"),
        (_formato(quantita="1.500", marca=None), "Latte UHT: una confezione è 1,5 l?"),
        (_formato(quantita="500", unita="g"), "Latte UHT Parmalat: una confezione è 500 g?"),
        (_formato(nome="Latte PARMALAT"), "Latte PARMALAT: una confezione è 1 l?"),
        (
            _formato("Banane", None, None, None, a_peso=True),
            "Banane: si pagano a peso, al kg?",
        ),
    ],
)
def test_la_domanda(formato: FormatoDaConfermare, testo: str) -> None:
    assert formati_home.testo_domanda(formato) == testo


class _Finta:
    def __init__(self, *nomi: str) -> None:
        self.formati = [_formato(nome=n, marca=None) for n in nomi]
        self.confermati: list[uuid.UUID] = []
        self.corretti: list[tuple[uuid.UUID, FormatoCorretto]] = []
        self.guasto = False

    def _controlla(self) -> None:
        if self.guasto:
            raise ConnectionRefusedError("LATTE 2,58")

    async def leggi(self, user_id: uuid.UUID) -> list[FormatoDaConfermare]:
        self._controlla()
        return self.formati

    async def conferma(self, user_id: uuid.UUID, product_id: uuid.UUID) -> None:
        self._controlla()
        self.confermati.append(product_id)

    async def correggi(
        self, user_id: uuid.UUID, product_id: uuid.UUID, formato: FormatoCorretto
    ) -> str | None:
        self._controlla()
        if formato.unita == "l":
            return GRUPPO_IN_KG
        self.corretti.append((product_id, formato))
        return None


@pytest.fixture
def finta() -> Iterator[_Finta]:
    finta = _Finta("Uno", "Due", "Tre", "Quattro")
    app.state.formati_home_di_test = FormatiHome(finta.leggi, finta.conferma, finta.correggi)
    yield finta
    del app.state.formati_home_di_test


@pytest.fixture
def utente(finta: _Finta, user: User) -> User:
    # `finta` prima: il main file la legge quando il `user` lo esegue.
    return user


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


def _domande(user: User) -> list[str]:
    elementi = sorted(user.find(marker="domanda-formato").elements, key=lambda e: e.id)
    return [e.text.split(":")[0] for e in elementi]


async def test_tre_domande_alla_volta_e_a_ogni_risposta_entra_la_successiva(
    utente: User, finta: _Finta
) -> None:
    await _entra(utente)
    await utente.should_see("Mi confermi il formato?")
    assert _domande(utente) == ["Uno", "Due", "Tre"]

    utente.find(marker=f"formato-si-{finta.formati[0].product_id}").click()

    await utente.should_see("Quattro: una confezione è 1 l?", retries=ATTESA)
    assert _domande(utente) == ["Due", "Tre", "Quattro"]
    assert finta.confermati == [finta.formati[0].product_id]


async def test_una_risposta_non_chiude_il_dialogo_aperto_su_un_altra_domanda(
    utente: User, finta: _Finta
) -> None:
    await _entra(utente)
    primo, secondo = finta.formati[0].product_id, finta.formati[1].product_id
    utente.find(marker=f"formato-no-{secondo}").click()
    await utente.should_see("Quanto è una confezione?")
    utente.find(marker="formato-quantita").type("250")

    # Due tocchi: la seconda risposta non trova più la domanda e non fa niente.
    si = utente.find(marker=f"formato-si-{primo}")
    si.click()
    si.click()

    await utente.should_see("Quattro: una confezione è 1 l?", retries=ATTESA)
    # I dialoghi di «Due» e «Tre» hanno ancora ciò che era scritto; quello di «Quattro» è nuovo.
    campi = utente.find(marker="formato-quantita").elements
    assert sorted(c.value for c in campi) == ["", "250", "250"]
    assert finta.confermati.count(primo) >= 1


async def test_non_lo_so_non_scrive_niente_e_finite_le_domande_la_carta_sparisce(
    utente: User, finta: _Finta
) -> None:
    await _entra(utente)

    for formato in finta.formati:
        await utente.should_see(marker=f"formato-salta-{formato.product_id}", retries=ATTESA)
        utente.find(marker=f"formato-salta-{formato.product_id}").click()

    await utente.should_not_see(marker="conferma-formati", retries=ATTESA)
    assert finta.confermati == [] and finta.corretti == []


async def test_no_apre_il_dialogo_e_salva_il_formato_scritto(utente: User, finta: _Finta) -> None:
    del finta.formati[1:]
    await _entra(utente)
    utente.find(marker=f"formato-no-{finta.formati[0].product_id}").click()
    await utente.should_see("Quanto è una confezione?")

    utente.find(marker="formato-quantita").type("500")
    # L'unità proposta è quella della stima, litri: il gruppo è in kg.
    utente.find(marker="formato-salva").click()
    await utente.should_see(GRUPPO_IN_KG, retries=ATTESA)
    await utente.should_see(marker="formato-apri-revisione")

    (unita,) = utente.find(marker="formato-unita").elements
    unita.value = "g"
    utente.find(marker="formato-salva").click()

    await utente.should_not_see(marker="conferma-formati", retries=ATTESA)
    assert finta.corretti == [(finta.formati[0].product_id, FormatoCorretto(False, "500", "g"))]


async def test_un_guasto_alla_scrittura_si_dice_e_la_domanda_resta(
    utente: User, finta: _Finta, caplog: pytest.LogCaptureFixture
) -> None:
    await _entra(utente)
    finta.guasto = True

    utente.find(marker=f"formato-si-{finta.formati[0].product_id}").click()

    await utente.should_see(MESSAGGIO_NON_SALVATO, retries=ATTESA)
    assert _domande(utente) == ["Uno", "Due", "Tre"]
    assert "LATTE" not in caplog.text


async def test_senza_domande_o_col_database_giu_la_home_non_ha_la_carta(
    utente: User, finta: _Finta, caplog: pytest.LogCaptureFixture
) -> None:
    formati, finta.formati = finta.formati, []
    await _entra(utente)
    await utente.should_not_see(marker="conferma-formati")

    finta.formati, finta.guasto = formati, True
    await utente.open("/")

    await utente.should_see(marker="frase-apertura")
    await utente.should_not_see(marker="conferma-formati")
    assert "Formati da confermare non letti: ConnectionRefusedError" in caplog.text
    assert "LATTE" not in caplog.text
