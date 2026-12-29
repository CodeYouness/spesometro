"""Ciclo della risposta e memoria della chat (ticket 05), col provider finto e Postgres."""

import asyncio
import dataclasses
import itertools
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from spesometro_core import RuoloChat
from spesometro_core.chat import GIRI_DI_TOOL_MASSIMI, MESSAGGIO_ERRORE, MESSAGGIO_TRONCATA
from spesometro_core.guardrail import LIMITI_DEFAULT
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.chat import RispostaChat
from spesometro_core.provider.finto import ProviderChatFinto, risposta_testo, risposta_tool
from spesometro_core.provider.listino import costo_usd
from spesometro_db import create_engine, create_session_factory
from spesometro_db.chat import (
    apri_conversazione,
    archivia_conversazione,
    conversazione_aperta,
    messaggi_aperti,
)
from spesometro_db.chat_risposta import (
    DomandaNonValida,
    Risposto,
    StrumentiChat,
    rispondi,
)
from spesometro_db.models import ChatMessage
from sqlalchemy import select

from packages.db.tests.integration.dati_magazzino import Fabbrica, utente
from packages.db.tests.integration.dati_volantini import offerta, volantino

OGGI = date(2026, 12, 7)
ADESSO = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
_SECONDI = itertools.count()


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _chiedi(
    fabbrica: Fabbrica, uid: uuid.UUID, provider: ProviderChatFinto, domanda: str = "Ciao?"
) -> Risposto:
    esito = await rispondi(
        fabbrica,
        user_id=uid,
        domanda=domanda,
        provider=provider,
        strumenti=StrumentiChat(fabbrica, user_id=uid, oggi=OGGI, incorporatore=None),
        # Un secondo in più a ogni lettura: domande e risposte in ordine come nella realtà.
        orologio=lambda: ADESSO + timedelta(seconds=next(_SECONDI)),
        oggi=OGGI,
        limiti=LIMITI_DEFAULT,
    )
    assert isinstance(esito, Risposto)
    return esito


async def _messaggi(fabbrica: Fabbrica) -> list[ChatMessage]:
    async with fabbrica() as session:
        return list(await session.scalars(select(ChatMessage).order_by(ChatMessage.creato_il)))


async def test_due_tool_poi_la_risposta_con_fonti_token_e_costo(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    flyer = await volantino(fabbrica, uid, catena="lidl", da=OGGI, a=date(2026, 12, 13))
    await offerta(fabbrica, uid, flyer, "Tonno all'olio", da=OGGI, a=date(2026, 12, 13), pagina=4)
    provider = ProviderChatFinto(
        [
            risposta_tool(("magazzino", {}), ("offerte_valide", {"testo": "tonno"})),
            risposta_testo("Il tonno è in offerta da Lidl a 1,29 €."),
        ]
    )

    esito = await _chiedi(fabbrica, uid, provider, "C'è il tonno in offerta?")

    assert esito.tool_chiamati == ("magazzino", "offerte_valide")
    domanda, risposta = await _messaggi(fabbrica)
    assert (domanda.ruolo, domanda.testo) == ("utente", "C'è il tonno in offerta?")
    assert risposta.testo == "Il tonno è in offerta da Lidl a 1,29 €."
    assert risposta.errore is False
    assert risposta.fonti == [
        {"tipo": "magazzino", "al": "2026-12-07"},
        {"tipo": "offerte", "catena": "lidl", "valida_fino_al": "2026-12-13", "pagine": [4]},
    ]
    assert (risposta.token_ingresso, risposta.token_uscita) == (2000, 150)
    atteso = costo_usd("mistral-small-2603", 1000, 50) + costo_usd("mistral-small-2603", 1000, 100)
    assert risposta.costo_usd == atteso == esito.costo_usd
    assert risposta.modello == "mistral-small-2603"
    # Il secondo giro vede i risultati dei tool, con gli id delle chiamate.
    secondo = provider.chiamate[1].messaggi
    assert [m.ruolo for m in secondo] == ["sistema", "utente", "assistente", "tool", "tool"]
    assert secondo[3].tool_call_id == "chiamata-0"
    assert json.loads(secondo[4].testo)["offerte"][0]["testo"] == "Tonno all'olio"
    assert "7/12/2026" in secondo[0].testo


async def test_senza_tool_le_fonti_sono_vuote(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)

    await _chiedi(fabbrica, uid, ProviderChatFinto([risposta_testo("Ciao!")]))

    _, risposta = await _messaggi(fabbrica)
    assert risposta.fonti == []


async def test_dopo_quattro_giri_il_modello_risponde_senza_tool(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    provider = ProviderChatFinto(
        [risposta_tool(("magazzino", {})) for _ in range(GIRI_DI_TOOL_MASSIMI)]
        + [risposta_testo("Basta così.")]
    )

    esito = await _chiedi(fabbrica, uid, provider)

    assert len(provider.chiamate) == GIRI_DI_TOOL_MASSIMI + 1
    assert all(c.tools for c in provider.chiamate[:-1])
    assert provider.chiamate[-1].tools == ()
    assert esito.risposta.testo == "Basta così."


async def test_argomenti_non_validi_tornano_al_modello_come_errore_breve(
    fabbrica: Fabbrica,
) -> None:
    uid = await utente(fabbrica)
    provider = ProviderChatFinto(
        [
            risposta_tool(("acquisti", {"testo": "latte", "user_id": str(uuid.uuid4())})),
            risposta_testo("Non ho il dato."),
        ]
    )

    await _chiedi(fabbrica, uid, provider)

    risultato = provider.chiamate[1].messaggi[-1]
    assert risultato.ruolo == "tool"
    assert json.loads(risultato.testo) == {"errore": "argomento non valido: user_id"}


async def test_un_tool_che_solleva_da_un_errore_breve_al_modello(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid = await utente(fabbrica)

    async def rotto(*args, **kwargs):
        raise RuntimeError("dati dell'utente nel messaggio")

    monkeypatch.setattr("spesometro_db.chat_strumenti.magazzino_per_chat", rotto)
    provider = ProviderChatFinto([risposta_tool(("magazzino", {})), risposta_testo("Non so.")])

    esito = await _chiedi(fabbrica, uid, provider)

    assert "non è riuscito" in provider.chiamate[1].messaggi[-1].testo
    assert esito.risposta.errore is False


@pytest.mark.parametrize(
    "guasto",
    [ConnectionError("rete"), TimeoutError(), None],  # None: risposta vuota
)
async def test_errore_del_servizio_salva_domanda_e_messaggio_fisso_col_costo(
    fabbrica: Fabbrica, guasto: Exception | None
) -> None:
    uid = await utente(fabbrica)
    seconda = risposta_testo("   ") if guasto is None else guasto
    provider = ProviderChatFinto([risposta_tool(("magazzino", {})), seconda])

    esito = await _chiedi(fabbrica, uid, provider)

    domanda, risposta = await _messaggi(fabbrica)
    assert domanda.testo == "Ciao?"
    assert (risposta.testo, risposta.errore, risposta.fonti) == (MESSAGGIO_ERRORE, True, None)
    assert risposta.costo_usd > 0  # la prima chiamata è stata pagata
    assert esito.risposta.errore is True


async def test_cancelled_error_sale_e_non_salva(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    provider = ProviderChatFinto([asyncio.CancelledError()])

    with pytest.raises(asyncio.CancelledError):
        await _chiedi(fabbrica, uid, provider)

    assert await _messaggi(fabbrica) == []


async def test_domanda_redatta_prima_di_salvarla_e_mandarla(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    provider = ProviderChatFinto([risposta_testo("Ok.")])

    await _chiedi(fabbrica, uid, provider, "Il mio codice fiscale è RSSMRA80A01H501U, e allora?")

    domanda, _ = await _messaggi(fabbrica)
    assert "RSSMRA80A01H501U" not in domanda.testo
    assert "RSSMRA80A01H501U" not in provider.chiamate[0].messaggi[-1].testo


@pytest.mark.parametrize("domanda", ["", "   ", "x" * 501])
async def test_domanda_vuota_o_troppo_lunga_non_si_salva(fabbrica: Fabbrica, domanda: str) -> None:
    uid = await utente(fabbrica)
    provider = ProviderChatFinto([])

    with pytest.raises(DomandaNonValida):
        await _chiedi(fabbrica, uid, provider, domanda)

    assert provider.chiamate == []
    assert await _messaggi(fabbrica) == []


async def test_al_modello_gli_ultimi_dieci_messaggi_senza_errori(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    for i in range(6):
        await _chiedi(fabbrica, uid, ProviderChatFinto([risposta_testo(f"risposta {i}")]), f"d{i}")
    await _chiedi(fabbrica, uid, ProviderChatFinto([ConnectionError()]), "andata male")
    provider = ProviderChatFinto([risposta_testo("ultima")])

    await _chiedi(fabbrica, uid, provider, "nuova")

    messaggi = provider.chiamate[0].messaggi
    storia = [m.testo for m in messaggi[1:-1]]
    assert storia == [
        "d1", "risposta 1", "d2", "risposta 2", "d3", "risposta 3", "d4", "risposta 4",
        "d5", "risposta 5",
    ]  # fmt: skip
    assert messaggi[-1].testo == "nuova"


async def test_nuova_conversazione_archivia_e_riparte_vuota(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    await _chiedi(fabbrica, uid, ProviderChatFinto([risposta_testo("prima")]))
    await _chiedi(fabbrica, altro, ProviderChatFinto([risposta_testo("dell'altro")]))

    async with fabbrica() as session, session.begin():
        assert await archivia_conversazione(session, user_id=uid, adesso=ADESSO)
    async with fabbrica() as session:
        assert await messaggi_aperti(session, user_id=uid) == []
        assert await conversazione_aperta(session, user_id=uid) is None
        assert len(await messaggi_aperti(session, user_id=altro)) == 2
    provider = ProviderChatFinto([risposta_testo("seconda")])
    await _chiedi(fabbrica, uid, provider, "di nuovo")

    assert [m.ruolo for m in provider.chiamate[0].messaggi] == ["sistema", "utente"]
    async with fabbrica() as session:
        aperti = await messaggi_aperti(session, user_id=uid)
    assert [(m.ruolo, m.testo) for m in aperti] == [
        (RuoloChat.UTENTE, "di nuovo"),
        (RuoloChat.ASSISTENTE, "seconda"),
    ]


async def test_apri_conversazione_e_idempotente(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    async with fabbrica() as session, session.begin():
        prima = await apri_conversazione(session, user_id=uid)
    async with fabbrica() as session, session.begin():
        seconda = await apri_conversazione(session, user_id=uid)
    assert prima == seconda


async def test_costo_salvato_coi_decimali_della_colonna(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    await _chiedi(fabbrica, uid, ProviderChatFinto([risposta_testo("ok", token_ingresso=1234)]))

    _, risposta = await _messaggi(fabbrica)
    assert risposta.costo_usd == Decimal("0.000245")  # 0,0002451 a 6 decimali


@pytest.mark.parametrize(
    "tagliata",
    [risposta_testo("Hai speso 12,40 € di caf"), risposta_tool(("magazzino", '{"solo_in'))],
    ids=["testo", "tool"],
)
async def test_una_risposta_tagliata_si_segnala_e_non_si_salva_come_buona(
    fabbrica: Fabbrica, tagliata: RispostaChat
) -> None:
    """Il limite di token del modello: mezza frase, o una tool call a metà, non è una risposta."""
    uid = await utente(fabbrica)
    provider = ProviderChatFinto(
        [dataclasses.replace(tagliata, motivo_arresto=MotivoArresto.TRONCATA)]
    )

    esito = await _chiedi(fabbrica, uid, provider)

    assert esito.tool_chiamati == ()
    _, risposta = await _messaggi(fabbrica)
    assert (risposta.testo, risposta.errore) == (MESSAGGIO_TRONCATA, True)
    assert risposta.costo_usd > 0
