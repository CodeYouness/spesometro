"""Il connettore MCP da capo a fondo su Postgres (ADR 0038): registrazione, consenso, token,
strumenti, rinnovo, scollega; isolamento tra utenti; Host e risorsa sbagliati."""

import base64
import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import crea_profilo
from spesometro_db.connettore import collegamenti_dell_utente, registra_client, scollega
from spesometro_db.lista import ListaApprovata
from spesometro_db.models import (
    Flyer,
    Job,
    Offer,
    Product,
    ProductGroup,
    Receipt,
    ReceiptLine,
    User,
)
from spesometro_web.connettore import Connettore, strumenti
from spesometro_web.connettore.indirizzi import indirizzo_connettore
from spesometro_web.connettore.oauth import DURATA_RICHIESTA, MASSIMO_RICHIESTE
from spesometro_web.connettore.registrazioni import (
    REGISTRAZIONI_L_ORA,
    REGISTRAZIONI_PER_INDIRIZZO,
)
from spesometro_web.salvataggio.conferma import Confermata, conferma_bozza
from spesometro_web.salvataggio.letture import job_di_estrazione
from spesometro_web.salvataggio.vista_bozza import scontrino_della_bozza
from spesometro_web.storage import StorageFinto
from sqlalchemy import func, insert, update

from .conftest import Fabbrica

BASE = "https://spesometro.example"
RITORNO = "https://claude.ai/api/mcp/auth_callback"
VERIFICATORE = "v" * 64
SFIDA = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFICATORE.encode()).digest()).decode().rstrip("=")
)


class Orologio:
    """L'ora vera più uno scarto: l'SDK controlla le scadenze con l'orologio di sistema."""

    def __init__(self) -> None:
        self.avanti = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.avanti


class Prova:
    def __init__(self, fabbrica: Fabbrica, *, caricamento_acceso: bool = True) -> None:
        self.fabbrica = fabbrica
        self.orologio = Orologio()
        self.connettore = Connettore(
            session_factory=fabbrica,
            indirizzo=indirizzo_connettore(BASE),
            segreto="segreto-di-prova",
            orologio=self.orologio,
            caricamento_acceso=caricamento_acceso,
        )
        self.app = FastAPI()
        self.connettore.monta(self.app)
        self.http: httpx2.AsyncClient
        self.registrazioni = 0

    @asynccontextmanager
    async def accesa(self) -> AsyncIterator["Prova"]:
        trasporto = httpx2.ASGITransport(app=self.app)
        async with (
            self.connettore.acceso(),
            httpx2.AsyncClient(transport=trasporto, base_url=BASE) as self.http,
        ):
            yield self

    async def registra(self, *ritorni: str, da: str = "", **campi: Any) -> httpx2.Response:
        """`da`: l'indirizzo che scrive il proxy; senza, uno nuovo a ogni registrazione."""
        self.registrazioni += 1
        return await self.http.post(
            "/register",
            headers={
                "X-Real-IP": da or f"indirizzo-{self.registrazioni}",
                "X-Forwarded-For": "100.0.1.9, 100.0.0.99",
            },
            json={"client_name": "Claude", "redirect_uris": list(ritorni or (RITORNO,))} | campi,
        )

    async def chiedi(self, client_id: str, **campi: str) -> httpx2.Response:
        return await self.http.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": RITORNO,
                "code_challenge": SFIDA,
                "code_challenge_method": "S256",
                "state": "stato-del-client",
                "resource": f"{BASE}/mcp",
            }
            | campi,
        )

    async def codice(self, user_id: uuid.UUID) -> tuple[str, str]:
        """Client registrato e codice dopo il consenso dell'utente."""
        client_id = (await self.registra()).json()["client_id"]
        risposta = await self.chiedi(client_id)
        assert risposta.status_code == 302, risposta.text
        consenso = urlsplit(risposta.headers["location"])
        assert f"{consenso.scheme}://{consenso.netloc}{consenso.path}" == f"{BASE}/collega"
        ritorno = self.connettore.accesso.approva(
            parse_qs(consenso.query)["richiesta"][0], user_id=user_id
        )
        assert ritorno is not None and ritorno.startswith(RITORNO + "?")
        query = parse_qs(urlsplit(ritorno).query)
        assert query["state"] == ["stato-del-client"]
        return client_id, query["code"][0]

    async def scambia(self, client_id: str, codice: str, **campi: str) -> httpx2.Response:
        return await self.http.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": codice,
                "redirect_uri": RITORNO,
                "code_verifier": VERIFICATORE,
            }
            | campi,
        )

    async def rinnova(self, client_id: str, rinnovo: str) -> httpx2.Response:
        return await self.http.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": rinnovo,
            },
        )

    async def collega(self, user_id: uuid.UUID) -> tuple[str, dict[str, Any]]:
        client_id, codice = await self.codice(user_id)
        risposta = await self.scambia(client_id, codice)
        assert risposta.status_code == 200, risposta.text
        return client_id, risposta.json()

    async def rpc(
        self, token: str | None, metodo: str, parametri: dict[str, Any] | None = None, **testate
    ) -> httpx2.Response:
        testate = {"accept": "application/json, text/event-stream"} | testate
        if token is not None:
            testate["authorization"] = f"Bearer {token}"
        corpo = {"jsonrpc": "2.0", "id": 1, "method": metodo, "params": parametri or {}}
        return await self.http.post("/mcp", json=corpo, headers=testate)

    async def usa(self, token: str, nome: str, **argomenti: Any) -> tuple[bool, dict[str, Any]]:
        risposta = await self.rpc(token, "tools/call", {"name": nome, "arguments": argomenti})
        assert risposta.status_code == 200, risposta.text
        esito = risposta.json()["result"]
        return esito.get("isError", False), json.loads(esito["content"][0]["text"])


async def _utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


# --- Accesso ----------------------------------------------------------------------------------


async def test_senza_token_401_con_i_metadati(fabbrica: Fabbrica) -> None:
    async with Prova(fabbrica).accesa() as p:
        for token in (None, "spa.falso", "x"):
            risposta = await p.rpc(token, "tools/list")
            assert risposta.status_code == 401
            assert (
                f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"'
                in risposta.headers["www-authenticate"]
            )


async def test_la_registrazione_da_solo_client_pubblici(fabbrica: Fabbrica) -> None:
    async with Prova(fabbrica).accesa() as p:
        risposta = await p.registra(token_endpoint_auth_method="client_secret_post")
        assert risposta.status_code == 201
        corpo = risposta.json()
        assert corpo["token_endpoint_auth_method"] == "none"
        assert not corpo.get("client_secret")
        rifiutata = await p.registra(RITORNO, "https://evil.test/callback")
        assert (rifiutata.status_code, rifiutata.json()["error"]) == (400, "invalid_redirect_uri")


async def test_ogni_indirizzo_registra_cinque_client_l_ora(fabbrica: Fabbrica) -> None:
    async with Prova(fabbrica).accesa() as p:
        for _ in range(REGISTRAZIONI_PER_INDIRIZZO):
            assert (await p.registra(da="100.0.0.1")).status_code == 201
        rifiutata = await p.registra(da="100.0.0.1")
        assert rifiutata.status_code == 429
        assert rifiutata.headers["retry-after"] == "3600"
        assert (await p.registra(da="100.0.0.2")).status_code == 201
        p.orologio.avanti = timedelta(hours=1, seconds=1)
        assert (await p.registra(da="100.0.0.1")).status_code == 201


async def test_un_tetto_comune_alle_registrazioni_conta_solo_quelle_ammesse(
    fabbrica: Fabbrica,
) -> None:
    async with Prova(fabbrica).accesa() as p:
        for _ in range(REGISTRAZIONI_L_ORA):  # quasi tutte rifiutate: un indirizzo solo
            await p.registra(da="100.0.0.1")
        for _ in range(REGISTRAZIONI_L_ORA - REGISTRAZIONI_PER_INDIRIZZO):
            assert (await p.registra()).status_code == 201
        assert (await p.registra()).status_code == 429


async def test_authorize_vuole_un_ritorno_ammesso_oggi(fabbrica: Fabbrica) -> None:
    vecchio = "https://assistente-di-prima.example/callback"
    await registra_client(fabbrica, client_id="vecchio", nome="x", redirect_uris=[vecchio])
    async with Prova(fabbrica).accesa() as p:
        risposta = await p.chiedi("vecchio", redirect_uri=vecchio)
        assert risposta.status_code == 400
        assert "location" not in risposta.headers


async def test_un_consenso_dato_prima_del_blocco_non_crea_il_collegamento(
    fabbrica: Fabbrica,
) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        client_id, codice = await p.codice(io)
        async with fabbrica() as session, session.begin():
            await session.execute(update(User).where(User.id == io).values(bloccato_il=func.now()))

        risposta = await p.scambia(client_id, codice)

        assert (risposta.status_code, risposta.json()["error"]) == (400, "invalid_grant")
    assert await collegamenti_dell_utente(fabbrica, user_id=io) == []


async def test_authorize_respinge_ritorno_e_risorsa_sbagliati(fabbrica: Fabbrica) -> None:
    async with Prova(fabbrica).accesa() as p:
        client_id = (await p.registra()).json()["client_id"]
        altrove = await p.chiedi(client_id, redirect_uri="https://claude.com/api/mcp/auth_callback")
        assert altrove.status_code == 400
        risorsa = await p.chiedi(client_id, resource="https://altro.example/mcp")
        assert "error=invalid_target" in risorsa.headers["location"]
        assert (await p.chiedi("sconosciuto")).status_code == 400


async def test_senza_login_memoria_e_spazio_hanno_un_limite(fabbrica: Fabbrica) -> None:
    async with Prova(fabbrica).accesa() as p:
        lungo = await p.registra("http://localhost/" + "a" * 600)
        assert lungo.json()["error"] == "invalid_redirect_uri"
        assert (await p.registra(client_uri="https://x.test/" + "a" * 300_000)).status_code == 413
        client_id = (await p.registra()).json()["client_id"]
        for campi in ({"state": "s" * 3000}, {"code_challenge": "x" * 3000}):
            risposta = await p.chiedi(client_id, **campi)
            assert "error=invalid_request" in risposta.headers["location"]
        altro = (await p.registra()).json()["client_id"]
        in_corso = urlsplit((await p.chiedi(altro)).headers["location"]).query
        for _ in range(MASSIMO_RICHIESTE + 5):
            assert (await p.chiedi(client_id)).status_code == 302
        assert p.connettore.accesso.richiesta(parse_qs(in_corso)["richiesta"][0]) is not None


async def test_claude_code_torna_su_una_porta_qualunque(fabbrica: Fabbrica) -> None:
    async with Prova(fabbrica).accesa() as p:
        client_id = (await p.registra("http://localhost/callback")).json()["client_id"]
        risposta = await p.chiedi(client_id, redirect_uri="http://localhost:51234/callback")
        assert risposta.status_code == 302


async def test_il_codice_vale_una_volta_e_solo_col_suo_verificatore(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        client_id, codice = await p.codice(io)
        sbagliato = await p.scambia(client_id, codice, code_verifier="w" * 64)
        assert sbagliato.json()["error"] == "invalid_grant"
        altro = (await p.registra()).json()["client_id"]
        assert (await p.scambia(altro, codice)).json()["error"] == "invalid_grant"
        assert (await p.scambia(client_id, codice)).status_code == 200
        assert (await p.scambia(client_id, codice)).json()["error"] == "invalid_grant"


async def test_la_richiesta_di_consenso_scade_e_si_usa_una_volta(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        client_id = (await p.registra()).json()["client_id"]

        async def nuova() -> str:
            dove = (await p.chiedi(client_id)).headers["location"]
            return parse_qs(urlsplit(dove).query)["richiesta"][0]

        accesso = p.connettore.accesso
        rifiutata = await nuova()
        ritorno = accesso.rifiuta(rifiutata)
        assert ritorno is not None and "error=access_denied" in ritorno
        assert accesso.approva(rifiutata, user_id=io) is None
        tardi = await nuova()
        p.orologio.avanti = DURATA_RICHIESTA
        assert accesso.approva(tardi, user_id=io) is None


async def test_rinnovo_e_riuso_di_un_token_vecchio(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        client_id, primi = await p.collega(io)
        p.orologio.avanti = timedelta(hours=1)
        assert (await p.rpc(primi["access_token"], "tools/list")).status_code == 401

        secondi = (await p.rinnova(client_id, primi["refresh_token"])).json()
        ripetuti = (await p.rinnova(client_id, primi["refresh_token"])).json()
        assert secondi["access_token"] == ripetuti["access_token"] != primi["access_token"]
        assert secondi["refresh_token"] == ripetuti["refresh_token"]
        assert (await p.rpc(secondi["access_token"], "tools/list")).status_code == 200

        altro = (await p.registra()).json()["client_id"]
        assert (await p.rinnova(altro, secondi["refresh_token"])).status_code == 400

        p.orologio.avanti += timedelta(minutes=2)
        riuso = await p.rinnova(client_id, primi["refresh_token"])
        assert riuso.json()["error"] == "invalid_grant"
        assert (await p.rpc(secondi["access_token"], "tools/list")).status_code == 401


async def test_scollega_e_revoca_spengono_subito_i_token(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        [c] = await collegamenti_dell_utente(fabbrica, user_id=io)
        await scollega(fabbrica, user_id=io, collegamento_id=c.id)
        assert (await p.rpc(token["access_token"], "tools/list")).status_code == 401

        client_id, token = await p.collega(io)
        revoca = await p.http.post(
            "/revoke", data={"client_id": client_id, "token": token["refresh_token"]}
        )
        assert revoca.status_code == 200
        assert await collegamenti_dell_utente(fabbrica, user_id=io) == []


async def test_host_e_origine_sbagliati_respinti(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        accesso = token["access_token"]
        assert (await p.rpc(accesso, "tools/list", host="evil.test")).status_code == 421
        assert (await p.rpc(accesso, "tools/list", origin="https://evil.test")).status_code == 403


# --- Strumenti --------------------------------------------------------------------------------


async def _dati(fabbrica: Fabbrica, user_id: uuid.UUID, parola: str) -> None:
    """Un gruppo comprato una volta e un'offerta abbinata, con `parola` nei nomi."""
    oggi = oggi_in_italia()
    group_id, product_id, receipt_id, flyer_id = (uuid.uuid4() for _ in range(4))
    validita = {"validita_da": oggi, "validita_a": oggi + timedelta(days=6)}
    comune = {"user_id": user_id}
    async with fabbrica() as session, session.begin():
        for tabella, valori in (
            (
                ProductGroup,
                {
                    "id": group_id,
                    "nome": f"latte {parola}",
                    "unita_base": "L",
                    "tipo_durata": "durata_stimata",
                    "durata_tipica_giorni": 7,
                },
            ),
            (
                Product,
                {
                    "id": product_id,
                    "group_id": group_id,
                    "nome": f"Latte {parola}",
                    "unita_base": "L",
                    "unita_di_vendita": "pezzo",
                    "dimensione_base": Decimal(1),
                    "fonte": "scontrino",
                },
            ),
            (
                Receipt,
                {
                    "id": receipt_id,
                    "catena": "lidl",
                    "data_ora": datetime.combine(oggi - timedelta(days=5), time(9, 0)),
                    "totale": Decimal(1),
                },
            ),
            (
                ReceiptLine,
                {
                    "receipt_id": receipt_id,
                    "product_id": product_id,
                    "testo_grezzo": f"LATTE {parola}",
                    "quantita": Decimal(1),
                    "prezzo": Decimal(1),
                    "fonte": "scontrino",
                    "fonte_id": receipt_id,
                },
            ),
            (
                Flyer,
                validita
                | {"id": flyer_id, "catena": "lidl", "tipo": "settimanale", "sha256": parola},
            ),
            (
                Offer,
                validita
                | {
                    "flyer_id": flyer_id,
                    "group_id": group_id,
                    "pagina": 1,
                    "testo_grezzo": f"Latte {parola}",
                    "prezzo_confezione": Decimal("1.29"),
                    "fonte": "volantino",
                    "fonte_id": flyer_id,
                },
            ),
        ):
            await session.execute(insert(tabella).values(**comune, **valori))


LETTURE = {
    "offerte_valide": {},
    "acquisti": {"testo": "latte"},
    "confronta_prezzi": {"testo": "latte"},
    "magazzino": {"solo_in_esaurimento": False},
    "lista_della_spesa": {},
}


async def test_ognuno_legge_solo_i_suoi_dati(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    await _dati(fabbrica, io, "mio")
    await _dati(fabbrica, altro, "altrui")

    async def lista(_: object, *, user_id: uuid.UUID) -> ListaApprovata:
        righe = [{"testo": "mio" if user_id == io else "altrui"}]
        adesso = datetime.now(UTC)
        return ListaApprovata(uuid.uuid4(), adesso, righe, Decimal(1), None, [], "")

    monkeypatch.setattr(strumenti, "ultima_approvata", lista)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        visti = set()
        for nome, argomenti in LETTURE.items():
            errore, dati = await p.usa(token["access_token"], nome, **argomenti)
            assert not errore, (nome, dati)
            testo = json.dumps(dati)
            assert "altrui" not in testo, nome
            if "mio" in testo:
                visti.add(nome)
            if nome != "lista_della_spesa":
                assert dati["fonti"], nome
        assert visti >= {"offerte_valide", "acquisti", "confronta_prezzi", "lista_della_spesa"}
        [c] = await collegamenti_dell_utente(fabbrica, user_id=io)
        assert (c.chiamate, c.nome_client) == (len(LETTURE), "Claude")


async def test_argomenti_sbagliati_e_strumenti_sconosciuti(fabbrica: Fabbrica) -> None:
    io, altro = await _utente(fabbrica), await _utente(fabbrica)
    async with Prova(fabbrica, caricamento_acceso=False).accesa() as p:
        _, token = await p.collega(io)
        accesso = token["access_token"]
        assert (await p.usa(accesso, "acquisti", testo="x", user_id=str(altro)))[0]
        assert (await p.usa(accesso, "lista_della_spesa", user_id=str(altro)))[0]
        for nome in ("cerca_nei_volantini", "registra_scontrino", "altro"):
            assert (await p.usa(accesso, nome))[0]
        elenco = (await p.rpc(accesso, "tools/list")).json()["result"]["tools"]
        assert {t["name"] for t in elenco} == set(LETTURE)


async def test_limite_al_minuto_per_utente(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(strumenti, "CHIAMATE_AL_MINUTO", 2)
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        esiti = [(await p.usa(token["access_token"], "offerte_valide"))[0] for _ in range(3)]
        assert esiti == [False, False, True]


# --- registra_scontrino -----------------------------------------------------------------------


def _scontrino(**campi: Any) -> dict[str, Any]:
    return {
        "catena": "lidl",
        "data": "2026-11-20",
        "ora": "09:12",
        "totale": 2.5,
        "righe": [
            {"testo_grezzo": "LATTE UHT", "quantita": 1, "prezzo": 1.0},
            {"testo_grezzo": "PANE tessera 123456789", "quantita": 1, "prezzo": 1.5},
        ],
    } | campi


async def _job_id(dati: dict[str, Any]) -> uuid.UUID:
    assert dati["da_confermare_qui"].startswith(f"{BASE}/scontrini/job/")
    return uuid.UUID(dati["da_confermare_qui"].rsplit("/", 1)[1])


async def test_la_bozza_si_conferma_come_le_altre(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        accesso = token["access_token"]
        errore, dati = await p.usa(accesso, "registra_scontrino", scontrino=_scontrino())
        assert not errore, dati
        job_id = await _job_id(dati)
        job = await job_di_estrazione(fabbrica, user_id=io, job_id=job_id)
        assert job is not None
        assert job.risultato["modello"] == "mcp:Claude"
        assert "123456789" not in json.dumps(job.risultato)

        _, di_nuovo = await p.usa(accesso, "registra_scontrino", scontrino=_scontrino())
        assert (di_nuovo["bozza"], await _job_id(di_nuovo)) == ("già aperta", job_id)

        esito = await conferma_bozza(
            fabbrica,
            StorageFinto(),
            user_id=io,
            job_id=job_id,
            scontrino=scontrino_della_bozza(job.risultato),
            adesso=datetime.now(UTC),
        )
        assert isinstance(esito, Confermata)
        errore, dati = await p.usa(accesso, "registra_scontrino", scontrino=_scontrino())
        assert errore and "già salvato" in dati["errore"]


async def test_somma_che_non_torna_e_dati_non_validi(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        accesso = token["access_token"]
        storto = _scontrino(totale=3.0)
        errore, dati = await p.usa(accesso, "registra_scontrino", scontrino=storto)
        assert errore and "somma 2,50, totale 3,00" in dati["errore"]
        errore, dati = await p.usa(
            accesso, "registra_scontrino", scontrino=storto, accetta_differenza=True
        )
        assert not errore and dati["differenza_dal_totale_euro"] == "-0.50"
        for sbagliato in (
            _scontrino(righe=[]),
            _scontrino(carta="1234"),
            _scontrino(data="2019-01-01"),
            _scontrino(
                totale=151, righe=[{"testo_grezzo": "PANE", "quantita": 1, "prezzo": 1}] * 151
            ),
            _scontrino(righe=[{"testo_grezzo": "x" * 201, "quantita": 1, "prezzo": 2.5}]),
        ):
            assert (await p.usa(accesso, "registra_scontrino", scontrino=sbagliato))[0]


@pytest.mark.parametrize(
    ("quante", "valori", "atteso"),
    [
        (15, {"creato_il": 0, "risultato": None}, "i 15 scontrini di oggi"),
        (10, {"creato_il": -48, "risultato": {"esito": "da_confermare"}}, "10 scontrini da conf"),
    ],
)
async def test_quota_del_giorno_e_bozze_aperte_come_nel_caricamento(
    fabbrica: Fabbrica, quante: int, valori: dict[str, Any], atteso: str
) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        async with fabbrica() as session, session.begin():
            for _ in range(quante):
                await session.execute(
                    insert(Job).values(
                        user_id=io,
                        tipo="estrazione_scontrino",
                        stato="done",
                        payload={},
                        risultato=valori["risultato"],
                        creato_il=p.orologio() + timedelta(hours=valori["creato_il"]),
                    )
                )
        errore, dati = await p.usa(
            token["access_token"], "registra_scontrino", scontrino=_scontrino()
        )
        assert errore and atteso in dati["errore"]


async def test_dieci_bozze_l_ora_come_i_caricamenti(fabbrica: Fabbrica) -> None:
    io = await _utente(fabbrica)
    async with Prova(fabbrica).accesa() as p:
        _, token = await p.collega(io)
        esiti = []
        for minuto in range(11):
            errore, _ = await p.usa(
                token["access_token"],
                "registra_scontrino",
                scontrino=_scontrino(ora=f"10:{minuto:02d}"),
            )
            esiti.append(errore)
        assert esiti == [False] * 10 + [True]
