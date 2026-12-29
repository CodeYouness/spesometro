"""Blocca, sblocca ed elimina un conto (S5-16), sul Postgres usa e getta."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

import asyncpg
import pytest
from spesometro_db import crea_profilo
from spesometro_db.coda import accoda, prendi_prossimo
from spesometro_db.demo.scenario import scenario
from spesometro_db.demo.seed import scrivi_scenario
from spesometro_db.eliminazione import (
    ERRORE_CONTO_BLOCCATO,
    TABELLE_DEL_CHECKPOINTER,
    stato_del_conto,
    tabelle_con_utente,
)
from spesometro_db.sessioni import SessioneAperta, salva_sessione
from spesometro_web import conto
from spesometro_web.conto import ATTESA_DOPO_IL_BLOCCO, Comando, LavoriAncoraInCorso, Rifiuto
from spesometro_web.storage import ErroreStorage, StorageFinto
from spesometro_web.supabase_auth import ErroreAuth, UtenteAuth
from sqlalchemy import text

IO, ALTRO, OWNER = (uuid.UUID(int=n) for n in (1, 2, 3))
EMAIL = "io@esempio.it"


class AuthFinta:
    def __init__(self) -> None:
        self.utenti = {IO: UtenteAuth(EMAIL, None), ALTRO: UtenteAuth("altro@esempio.it", None)}
        self.guasta = False

    async def leggi(self, user_id: uuid.UUID) -> UtenteAuth | None:
        return self.utenti.get(user_id)

    async def elimina(self, user_id: uuid.UUID) -> None:
        if self.guasta:
            raise ErroreAuth("HTTP 503")
        self.utenti.pop(user_id, None)


class Prova:
    def __init__(self, fabbrica, database_url: str) -> None:
        self.fabbrica, self.database_url = fabbrica, database_url
        self.adesso = datetime(2026, 12, 29, 12, tzinfo=UTC)
        self.auth = AuthFinta()
        self.storage, self.volantini = StorageFinto(), StorageFinto()
        self.ambiente = {"OWNER_USER_ID": str(OWNER)}
        self.attese = 0
        self.durante_l_attesa: Callable[[], Awaitable[None]] | None = None

    async def sql(self, query: str, *args: object) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(self.database_url)
        try:
            return await conn.fetch(query, *args)
        finally:
            await conn.close()

    async def _aspetta(self, secondi: float) -> None:
        self.attese += 1
        if self.durante_l_attesa is not None:
            await self.durante_l_attesa()

    @property
    def comando(self) -> Comando:
        return Comando(
            session_factory=self.fabbrica,
            storage=self.storage,
            storage_volantini=self.volantini,
            auth=self.auth,
            ambiente=self.ambiente,
            orologio=lambda: self.adesso,
            aspetta=self._aspetta,
        )

    async def riempi(self, user_id: uuid.UUID) -> str:
        """Scontrini, volantini, magazzino, sessione, lavoro, lista coi checkpoint e file."""
        async with self.fabbrica() as session, session.begin():
            await scrivi_scenario(session, user_id, scenario(date(2026, 12, 29)))
        await salva_sessione(
            self.fabbrica, f"s-{user_id}", SessioneAperta(user_id, "x@x.it", self.adesso)
        )
        await accoda(self.fabbrica, user_id=user_id, tipo="estrazione_scontrino", payload=None)
        thread = await self.checkpoint(user_id)
        for deposito in (self.storage, self.volantini):
            await deposito.carica(f"{user_id}/j", b"x", "image/png")
        await self.volantini.carica(f"{user_id}/v/pagina-001", b"x", "image/png")
        return thread

    async def checkpoint(self, user_id: uuid.UUID) -> str:
        lista = uuid.uuid4()
        await self.sql("INSERT INTO shopping_list (id, user_id) VALUES ($1, $2)", lista, user_id)
        await self.sql(
            "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES ($1, 'c', '{}')",
            str(lista),
        )
        return str(lista)

    async def righe(self, user_id: uuid.UUID) -> int:
        tabelle = tabelle_con_utente()
        assert len(tabelle) > 15
        quante = len(await self.sql("SELECT 1 FROM app_user WHERE id = $1", user_id))
        for t in tabelle:
            [riga] = await self.sql(
                f"SELECT count(*) AS n FROM {t.name} WHERE user_id = $1", user_id
            )
            quante += riga["n"]
        return quante

    async def checkpoint_rimasti(self) -> int:
        return sum([len(await self.sql(f"SELECT 1 FROM {t}")) for t in TABELLE_DEL_CHECKPOINTER])

    async def blocca_da_tempo(self) -> None:
        await self.comando.blocca(IO)
        self.adesso += ATTESA_DOPO_IL_BLOCCO


@pytest.fixture
async def prova(fabbrica, database_url: str) -> Prova:
    return Prova(fabbrica, database_url)


async def test_l_eliminazione_non_lascia_nulla_e_non_tocca_gli_altri(prova: Prova) -> None:
    await prova.riempi(IO)
    # Le righe dello scenario hanno id fissi: per l'altro conto bastano lista, file e sessione.
    await crea_profilo(prova.fabbrica, ALTRO)
    await prova.checkpoint(ALTRO)
    await prova.storage.carica(f"{ALTRO}/j", b"x", "image/png")
    prima = await prova.righe(ALTRO)
    assert await prova.righe(IO) > 300

    primo = await prova.comando.elimina(IO, EMAIL)
    assert "niente ancora cancellato" in primo
    assert await prova.righe(IO) > 300
    prova.adesso += ATTESA_DOPO_IL_BLOCCO
    secondo = await prova.comando.elimina(IO, EMAIL.upper())

    assert "eliminato" in secondo and "(3 tolti)" in secondo
    assert await prova.righe(IO) == 0
    assert IO not in prova.auth.utenti
    assert prova.volantini.oggetti == {}
    assert set(prova.storage.oggetti) == {f"{ALTRO}/j"}
    assert await prova.righe(ALTRO) == prima
    assert await prova.checkpoint_rimasti() == 1


async def test_senza_conferma_solo_il_riepilogo(prova: Prova) -> None:
    await prova.riempi(IO)
    prima = await prova.righe(IO)
    prova.ambiente = {}  # neanche `OWNER_USER_ID` serve per guardare

    testo = await prova.comando.elimina(IO, None)

    assert "attivo" in testo and EMAIL in testo
    assert "Scontrini: 26, ultimo del 25/12/2026" in testo
    assert "receipt_line 326" in testo and "checkpoint 1" in testo
    assert "1 di scontrini, 2 di volantini" in testo
    assert await prova.righe(IO) == prima


@pytest.mark.parametrize("variabile", ["OWNER_USER_ID", "DEMO_USER_ID", "CATALOGO_USER_ID"])
async def test_demo_catalogo_e_proprietario_non_si_eliminano(prova: Prova, variabile: str) -> None:
    await crea_profilo(prova.fabbrica, IO)
    # Il catalogo è protetto anche da spento: `CATALOGO_CONDIVISO` qui non c'è.
    prova.ambiente[variabile] = str(IO)

    with pytest.raises(Rifiuto, match="non si elimina"):
        await prova.comando.elimina(IO, EMAIL)

    assert (await stato_del_conto(prova.fabbrica, IO)).bloccato_il is None


async def test_senza_owner_user_id_non_si_elimina(prova: Prova) -> None:
    await crea_profilo(prova.fabbrica, IO)
    prova.ambiente = {}

    with pytest.raises(Rifiuto, match="OWNER_USER_ID"):
        await prova.comando.elimina(IO, EMAIL)


async def test_una_conferma_sbagliata_non_scrive_nulla(prova: Prova) -> None:
    await crea_profilo(prova.fabbrica, IO)

    for sbagliata in ("altro@esempio.it", str(IO), ""):
        with pytest.raises(Rifiuto, match="conferma"):
            await prova.comando.elimina(IO, sbagliata)

    assert (await stato_del_conto(prova.fabbrica, IO)).bloccato_il is None


async def test_un_conto_senza_utente_auth_si_conferma_con_l_uuid(prova: Prova) -> None:
    await crea_profilo(prova.fabbrica, IO)
    prova.auth.utenti.clear()
    await prova.blocca_da_tempo()

    assert "eliminato" in await prova.comando.elimina(IO, str(IO))
    assert await prova.righe(IO) == 0


async def test_un_blocco_troppo_recente_non_basta(prova: Prova) -> None:
    await crea_profilo(prova.fabbrica, IO)
    await prova.comando.blocca(IO)
    prova.adesso += ATTESA_DOPO_IL_BLOCCO - timedelta(seconds=1)

    with pytest.raises(Rifiuto, match="troppo recente"):
        await prova.comando.elimina(IO, EMAIL)

    assert await prova.righe(IO) == 1


@pytest.mark.parametrize("passo", ["scontrini", "volantini", "auth", "righe", "dopo le righe"])
async def test_un_errore_a_un_passo_si_riprende_rilanciando(
    prova: Prova, passo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await prova.riempi(IO)
    await prova.blocca_da_tempo()

    async def rotto(*_: object, **__: object) -> None:
        raise ErroreStorage("giù")

    with monkeypatch.context() as m:
        if passo in ("scontrini", "volantini"):
            m.setattr(prova.storage if passo == "scontrini" else prova.volantini, "elimina", rotto)
        elif passo == "auth":
            prova.auth.guasta = True
        else:
            funzione = "cancella_conto" if passo == "righe" else "cancella_checkpoint_orfani"
            m.setattr(conto, funzione, rotto)
        with pytest.raises((ErroreStorage, ErroreAuth)):
            await prova.comando.elimina(IO, EMAIL)
    prova.auth.guasta = False
    stato = await stato_del_conto(prova.fabbrica, IO)
    if passo == "dopo le righe":
        assert stato is None
    else:
        assert stato.eliminazione_chiesta_il is not None  # la riga c'è ancora e porta lo stato
        with pytest.raises(Rifiuto):
            await prova.comando.sblocca(IO)

    # L'email può non esserci più: a eliminazione cominciata non si richiede, e finita la riga la
    # risposta allo stesso comando dice come concludere.
    if passo == "dopo le righe":
        with pytest.raises(Rifiuto, match=f"--conferma {IO}"):
            await prova.comando.elimina(IO, EMAIL)
    conferma = str(IO) if passo == "dopo le righe" else "qualunque"
    assert "eliminato" in await prova.comando.elimina(IO, conferma)

    assert await prova.righe(IO) == 0
    assert prova.storage.oggetti == prova.volantini.oggetti == {}
    assert await prova.checkpoint_rimasti() == 0


async def test_si_aspettano_i_lavori_in_corso(prova: Prova) -> None:
    async def finisce_al_secondo_giro() -> None:
        if prova.attese == 2:
            async with prova.fabbrica() as session, session.begin():
                await session.execute(text("UPDATE job SET stato = 'done'"))

    await crea_profilo(prova.fabbrica, IO)
    await accoda(prova.fabbrica, user_id=IO, tipo="t", payload=None)
    assert await prendi_prossimo(prova.fabbrica, ["t"], adesso=prova.adesso) is not None
    await prova.blocca_da_tempo()

    with pytest.raises(LavoriAncoraInCorso):
        await prova.comando.elimina(IO, EMAIL)
    assert IO in prova.auth.utenti
    assert await prova.righe(IO) == 2

    prova.attese = 0
    prova.durante_l_attesa = finisce_al_secondo_giro
    assert "eliminato" in await prova.comando.elimina(IO, EMAIL)
    assert prova.attese == 2


async def test_i_file_arrivati_durante_l_eliminazione_spariscono(prova: Prova) -> None:
    await crea_profilo(prova.fabbrica, IO)
    await prova.blocca_da_tempo()
    elimina = prova.auth.elimina

    async def con_un_caricamento_tardivo(user_id: uuid.UUID) -> None:
        await prova.volantini.carica(f"{IO}/tardi/pagina-001", b"x", "image/png")
        await elimina(user_id)

    prova.auth.elimina = con_un_caricamento_tardivo  # type: ignore[method-assign]

    assert "(1 tolti)" in await prova.comando.elimina(IO, EMAIL)
    assert prova.volantini.oggetti == {}


async def test_cio_che_resta_si_rilegge_e_si_dice(
    prova: Prova, monkeypatch: pytest.MonkeyPatch
) -> None:
    await prova.riempi(IO)
    await prova.blocca_da_tempo()

    async def nulla(*_: object) -> int:
        return 0

    async def solo_la_riga(fabbrica: object, user_id: uuid.UUID) -> None:
        await prova.sql("DELETE FROM app_user WHERE id = $1", user_id)

    monkeypatch.setattr(conto, "cancella_checkpoint_orfani", nulla)
    monkeypatch.setattr(conto, "cancella_conto", solo_la_riga)
    monkeypatch.setattr(prova.auth, "elimina", nulla)

    with pytest.raises(Rifiuto, match=r"checkpoint: 1; utente in Supabase Auth: sì"):
        await prova.comando.elimina(IO, EMAIL)


async def test_blocca_chiude_lavori_sessioni_e_collegamenti_e_sblocca_riapre(
    prova: Prova,
) -> None:
    await crea_profilo(prova.fabbrica, IO)
    await crea_profilo(prova.fabbrica, ALTRO)
    for uid in (IO, ALTRO):
        await accoda(prova.fabbrica, user_id=uid, tipo="t", payload=None)
        await salva_sessione(
            prova.fabbrica, f"s-{uid}", SessioneAperta(uid, "x@x.it", prova.adesso)
        )
    await prova.sql("INSERT INTO mcp_client (id, nome, redirect_uris) VALUES ('c', 'n', '{}')")
    for uid in (IO, ALTRO):
        await prova.sql(
            "INSERT INTO mcp_collegamento"
            " (id, user_id, client_id, risorsa, sale, ruotato_il, creato_il)"
            " VALUES ($1, $2, 'c', 'r', 's', now(), now())",
            uuid.uuid4(),
            uid,
        )

    await prova.comando.blocca(IO)

    assert {
        (r["user_id"], r["stato"], r["errore"]) for r in await prova.sql("SELECT * FROM job")
    } == {
        (IO, "failed", ERRORE_CONTO_BLOCCATO),
        (ALTRO, "pending", None),
    }
    assert [r["user_id"] for r in await prova.sql("SELECT user_id FROM sessione_accesso")] == [
        ALTRO
    ]
    assert [r["user_id"] for r in await prova.sql("SELECT user_id FROM mcp_collegamento")] == [
        ALTRO
    ]
    quando = (await stato_del_conto(prova.fabbrica, IO)).bloccato_il
    prova.adesso += timedelta(hours=1)
    await prova.comando.blocca(IO)
    assert (await stato_del_conto(prova.fabbrica, IO)).bloccato_il == quando

    await prova.comando.sblocca(IO)
    assert (await stato_del_conto(prova.fabbrica, IO)).bloccato_il is None
    with pytest.raises(Rifiuto):
        await prova.comando.sblocca(IO)
    with pytest.raises(Rifiuto):
        await prova.comando.blocca(uuid.uuid4())
