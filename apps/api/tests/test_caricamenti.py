"""Limite di byte e sessione sui caricamenti, sull'app vera: FastAPI esterna con NiceGUI montato
da `ui.run_with` (S5-13, ADR 0044). Nessuna rete: la sessione aperta arriva dal ripristino dopo un
deploy (ADR 0042), con una lettura finta al posto del database.
"""

import base64
import json
import re
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from nicegui import ui
from nicegui.client import Client
from spesometro_api.main import app, impostazioni
from spesometro_db.sessioni import SessioneAperta
from spesometro_web.sessione import cookie_di_sessione
from spesometro_web.volantini.caricamento import CARICAMENTO_MASSIMO_BYTE

MB = 1024 * 1024
CONFINE = "confine-di-prova"
COOKIE = cookie_di_sessione(solo_https=True)  # come in produzione
SESSIONI_APERTE: set[str] = set()  # gli id di chi è entrato (`_entra`)
TIPO = {"content-type": f"multipart/form-data; boundary={CONFINE}"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    async def aperta(_: object, id_sessione: str, **kwargs: object) -> SessioneAperta | None:
        if id_sessione not in SESSIONI_APERTE:
            return None
        return SessioneAperta(uuid.uuid4(), "a@b.it", datetime.now(UTC))

    monkeypatch.setattr("spesometro_web.archivio_sessioni.leggi_sessione", aperta)
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as client:
        yield client


@pytest.fixture
def ricevuti(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Le dimensioni dei file consegnati alla pagina: vuota se il gestore non è partito."""
    dimensioni: list[int] = []

    async def segna(self: ui.upload, files: list[ui.upload.FileUpload]) -> None:
        dimensioni.extend(f.size() for f in files)

    monkeypatch.setattr(ui.upload, "handle_uploads", segna)
    return dimensioni


def _entra(client: TestClient) -> str:
    """Il cookie firmato di una sessione aperta con un id nuovo, come quello che il browser ha
    già."""
    id_sessione = str(uuid.uuid4())
    SESSIONI_APERTE.add(id_sessione)
    dati = base64.b64encode(json.dumps({"id": id_sessione}).encode())
    firmato = TimestampSigner(impostazioni.storage_secret).sign(dati).decode()
    client.cookies.clear()
    client.cookies.set(COOKIE, firmato, domain="testserver.local", path="/")
    return firmato


def _pagina_aperta(client: TestClient, percorso: str) -> tuple[Client, ui.upload]:
    """Una pagina di caricamento aperta con la sessione, e il suo uploader."""
    pagina = client.get(percorso)
    assert pagina.status_code == 200
    [trovato] = [
        (c, elemento)
        for c in Client.instances.values()
        if str(c.id) in pagina.text
        for elemento in c.elements.values()
        # Ogni pagina ha anche quello del tasto «Foto» della barra.
        if isinstance(elemento, ui.upload) and "caricamento-barra" not in elemento._markers
    ]
    return trovato


def _rotta(client: TestClient) -> str:
    _, uploader = _pagina_aperta(client, "/volantini/carica")
    rotta = uploader.props["url"]
    assert re.fullmatch(r"/_nicegui/client/[^/]+/upload/\d+", rotta)
    return rotta


class _Corpo:
    """Un multipart con un file di `byte` zeri, a pezzi da 1 MB: `inviati` conta quelli letti."""

    def __init__(self, byte: int) -> None:
        self.inviati = 0
        testa = (
            f"--{CONFINE}\r\n"
            'Content-Disposition: form-data; name="f"; filename="v.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode()
        interi, resto = divmod(byte, MB)
        self._pezzi = [testa, *[b"\0" * MB] * interi, b"\0" * resto, f"\r\n--{CONFINE}--".encode()]

    def __len__(self) -> int:
        return sum(map(len, self._pezzi))

    def flusso(self) -> Iterator[bytes]:
        for pezzo in self._pezzi:
            self.inviati += 1
            yield pezzo


def test_un_caricamento_nei_limiti_arriva_alla_pagina(
    client: TestClient, ricevuti: list[int]
) -> None:
    _entra(client)

    risposta = client.post(_rotta(client), content=_Corpo(2 * MB).flusso(), headers=TIPO)

    assert risposta.status_code == 200
    assert ricevuti == [2 * MB]


def test_oltre_il_limite_dichiarato_413_senza_leggere_il_corpo(
    client: TestClient, ricevuti: list[int]
) -> None:
    _entra(client)
    corpo = _Corpo(CARICAMENTO_MASSIMO_BYTE)  # più l'involucro del multipart

    risposta = client.post(
        _rotta(client),
        content=corpo.flusso(),
        headers=TIPO | {"content-length": str(len(corpo))},
    )

    assert risposta.status_code == 413
    assert ricevuti == []
    assert corpo.inviati == 0


def _stato_a_pezzi(client: TestClient, rotta: str, corpo: _Corpo, sessione: str) -> int:
    """Lo stato della risposta a un corpo che arriva a pezzi, senza `Content-Length`, come dal
    server vero: `TestClient` lo leggerebbe tutto prima di consegnarlo."""
    pezzi = corpo.flusso()
    stati: list[int] = []

    async def receive() -> dict[str, object]:
        pezzo = next(pezzi, None)
        return {"type": "http.request", "body": pezzo or b"", "more_body": pezzo is not None}

    async def send(messaggio: dict[str, object]) -> None:
        if messaggio["type"] == "http.response.start":
            stati.append(messaggio["status"])

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": rotta,
        "raw_path": rotta.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", TIPO["content-type"].encode()),
            (b"cookie", f"{COOKIE}={sessione}".encode()),
        ],
        "client": ("testclient", 1),
        "server": ("testserver", 443),
        "state": {},
    }
    assert client.portal is not None
    client.portal.call(app, scope, receive, send)
    [stato] = stati
    return stato


def test_senza_dimensione_dichiarata_413_appena_si_supera_il_limite(
    client: TestClient, ricevuti: list[int]
) -> None:
    sessione = _entra(client)
    corpo = _Corpo(CARICAMENTO_MASSIMO_BYTE + 10 * MB)

    assert _stato_a_pezzi(client, _rotta(client), corpo, sessione) == 413
    assert ricevuti == []
    assert corpo.inviati <= CARICAMENTO_MASSIMO_BYTE // MB + 2


def test_senza_sessione_401_senza_leggere_il_corpo(client: TestClient, ricevuti: list[int]) -> None:
    _entra(client)
    rotta = _rotta(client)
    client.cookies.clear()
    corpo = _Corpo(MB)

    risposta = client.post(rotta, content=corpo.flusso(), headers=TIPO)

    assert risposta.status_code == 401
    assert "location" not in risposta.headers
    assert ricevuti == []
    assert corpo.inviati == 0


def test_dopo_un_deploy_il_caricamento_ritrova_la_sessione(
    client: TestClient, ricevuti: list[int]
) -> None:
    _entra(client)
    rotta = _rotta(client)
    _entra(client)  # un altro id: lo storage è vuoto, la sessione è solo nell'archivio

    risposta = client.post(rotta, content=_Corpo(10).flusso(), headers=TIPO)

    assert risposta.status_code == 200
    assert ricevuti == [10]


@pytest.mark.parametrize(
    "variante",
    [
        lambda r: f"{r}/",
        lambda r: r.upper(),
        lambda r: r.replace("upload", "Upload"),
        lambda r: r.replace("upload", "%75pload"),
        lambda r: r.replace("/upload/", "%2Fupload%2F"),
        lambda r: r.replace("_nicegui", "%5Fnicegui"),
        lambda r: f"{r}%20",
        lambda r: f"{r}%0A",
        lambda r: f"/{r}",
        lambda r: r.replace("/upload/", "//upload/"),
        lambda r: r.replace("/upload/", "/upload//"),
        lambda r: r.replace("/client/", "/./client/"),
    ],
    ids=[
        "barra finale",
        "maiuscole",
        "maiuscola",
        "lettera codificata",
        "barre codificate",
        "prefisso codificato",
        "spazio in fondo",
        "a capo in fondo",
        "doppio slash davanti",
        "doppio slash in mezzo",
        "doppio slash prima dell'id",
        "punto",
    ],
)
def test_senza_sessione_nessuna_forma_del_percorso_consegna_il_file(
    client: TestClient, ricevuti: list[int], variante: Callable[[str], str]
) -> None:
    _entra(client)
    rotta = variante(_rotta(client))
    client.cookies.clear()

    risposta = client.post(
        f"https://testserver{rotta}",
        content=b"".join(_Corpo(10).flusso()),
        headers=TIPO,
        follow_redirects=True,
    )

    assert ricevuti == []
    assert risposta.status_code >= 400 or risposta.url.path == "/login"


@pytest.mark.parametrize(
    ("percorso", "byte", "messaggio"),
    [
        ("/scontrini/carica", 5 * MB + 1, "File troppo grande: il massimo è 5 MB."),
        ("/volantini/carica", 25 * MB + 1, "PDF troppo grande: il massimo è 25 MB."),
        ("/volantini/carica", 5 * MB + 1, "Immagine troppo grande: il massimo è 5 MB per pagina."),
    ],
    ids=["scontrino", "pdf", "pagina"],
)
def test_il_gestore_della_pagina_respinge_un_file_oltre_il_suo_limite(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    percorso: str,
    byte: int,
    messaggio: str,
) -> None:
    """Dalla richiesta al messaggio, coi gestori veri: il file non si legge mai per intero."""

    async def mai(self: ui.upload.FileUpload) -> bytes:
        raise AssertionError("un file oltre il limite non si legge per intero")

    monkeypatch.setattr(ui.upload.SmallFileUpload, "read", mai)
    monkeypatch.setattr(ui.upload.LargeFileUpload, "read", mai)
    _entra(client)
    pagina, uploader = _pagina_aperta(client, percorso)

    risposta = client.post(uploader.props["url"], content=_Corpo(byte).flusso(), headers=TIPO)

    assert risposta.status_code == 200  # la richiesta sta nel limite dell'app: decide la pagina
    [esito] = [
        e
        for e in pagina.elements.values()
        if isinstance(e, ui.label) and "esito-caricamento" in e._markers
    ]
    entro = time.monotonic() + 5
    while not esito.text and time.monotonic() < entro:
        time.sleep(0.02)
    assert (esito.text, esito.visible) == (messaggio, True)
