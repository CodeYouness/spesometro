"""Client dello Storage Supabase (mock `httpx2-pytest`, nessuna rete) e Storage finto."""

import httpx2
import pytest
from spesometro_web.storage import (
    VOCI_PER_PAGINA,
    ClienteSupabaseStorage,
    Elenco,
    ErroreStorage,
    StorageFinto,
    conta_oggetti,
    svuota,
)

BASE = "https://prog.supabase.co"
CHIAVE = "sb_secret_non-deve-uscire"
PERCORSO = "11111111-2222-3333-4444-555555555555/66666666-7777-8888-9999-000000000000"
OGGETTO = f"{BASE}/storage/v1/object/receipts/{PERCORSO}"


def _cliente() -> ClienteSupabaseStorage:
    return ClienteSupabaseStorage(BASE, CHIAVE)


async def test_carica_invia_i_byte_nel_bucket_receipts_con_la_chiave(httpx2_mock) -> None:
    httpx2_mock.add_response(method="POST", url=OGGETTO, json={"Key": f"receipts/{PERCORSO}"})

    await _cliente().carica(PERCORSO, b"\x89PNG-finto", "image/png")

    richiesta = httpx2_mock.get_request()
    assert richiesta.headers["apikey"] == CHIAVE
    assert richiesta.headers["content-type"] == "image/png"
    # Un `Job` ripetuto riscrive lo stesso percorso.
    assert richiesta.headers["x-upsert"] == "true"
    assert richiesta.content == b"\x89PNG-finto"


async def test_scarica_restituisce_i_byte_dell_oggetto(httpx2_mock) -> None:
    httpx2_mock.add_response(
        method="GET",
        url=f"{BASE}/storage/v1/object/authenticated/receipts/{PERCORSO}",
        match_headers={"apikey": CHIAVE},
        content=b"\xff\xd8JPEG-finto",
    )

    assert await _cliente().scarica(PERCORSO) == b"\xff\xd8JPEG-finto"


async def test_elimina_un_oggetto_esistente(httpx2_mock) -> None:
    httpx2_mock.add_response(
        method="DELETE",
        url=f"{BASE}/storage/v1/object/receipts",
        match_headers={"apikey": CHIAVE},
        match_json={"prefixes": [PERCORSO]},
        json=[{"name": PERCORSO, "bucket_id": "receipts"}],
    )

    await _cliente().elimina(PERCORSO)

    assert len(httpx2_mock.get_requests()) == 1


async def test_elimina_un_oggetto_assente_non_e_un_errore(httpx2_mock) -> None:
    # Storage risponde 200 con la lista degli oggetti davvero eliminati: vuota se non c'era.
    httpx2_mock.add_response(
        method="DELETE", url=f"{BASE}/storage/v1/object/receipts", status_code=200, json=[]
    )

    await _cliente().elimina(PERCORSO)


OPERAZIONI = {
    "carica": lambda c: c.carica(PERCORSO, b"x", "image/jpeg"),
    "scarica": lambda c: c.scarica(PERCORSO),
    "elimina": lambda c: c.elimina(PERCORSO),
    "elenca": lambda c: c.elenca("u/"),
}


@pytest.mark.parametrize("operazione", OPERAZIONI)
@pytest.mark.parametrize("stato", [500, 502, 503])
async def test_un_5xx_e_un_errore_dello_storage(httpx2_mock, operazione: str, stato: int) -> None:
    httpx2_mock.add_response(status_code=stato, json={"error": "boom"})

    with pytest.raises(ErroreStorage):
        await OPERAZIONI[operazione](_cliente())


@pytest.mark.parametrize("operazione", OPERAZIONI)
@pytest.mark.parametrize(
    "errore", [httpx2.ReadTimeout("lento"), httpx2.ConnectError("giù")], ids=["timeout", "rete"]
)
async def test_timeout_e_rete_sono_errori_dello_storage(
    httpx2_mock, operazione: str, errore: Exception
) -> None:
    httpx2_mock.add_exception(errore)

    with pytest.raises(ErroreStorage):
        await OPERAZIONI[operazione](_cliente())


@pytest.mark.parametrize("operazione", OPERAZIONI)
async def test_una_risposta_inattesa_e_un_errore_dello_storage(
    httpx2_mock, operazione: str
) -> None:
    httpx2_mock.add_response(status_code=404, json={"statusCode": "404", "error": "not_found"})

    with pytest.raises(ErroreStorage):
        await OPERAZIONI[operazione](_cliente())


def test_la_repr_del_cliente_non_contiene_la_chiave() -> None:
    assert CHIAVE not in repr(_cliente())
    assert CHIAVE not in str(_cliente())


@pytest.mark.parametrize("operazione", OPERAZIONI)
@pytest.mark.parametrize("guasto", ["5xx", "timeout", "404"])
async def test_la_chiave_non_compare_negli_errori_ne_nei_log(
    httpx2_mock, caplog, operazione: str, guasto: str
) -> None:
    if guasto == "timeout":
        httpx2_mock.add_exception(httpx2.ReadTimeout("lento"))
    else:
        httpx2_mock.add_response(status_code=503 if guasto == "5xx" else 404, text="errore")

    with caplog.at_level("DEBUG"), pytest.raises(ErroreStorage) as info:
        await OPERAZIONI[operazione](_cliente())

    errore = info.value
    catena = [errore, errore.__cause__, errore.__context__]
    assert all(CHIAVE not in f"{e!s} {e!r}" for e in catena if e is not None)
    assert CHIAVE not in caplog.text


async def test_storage_finto_scarica_gli_stessi_byte_caricati() -> None:
    storage = StorageFinto()

    await storage.carica(PERCORSO, b"\xff\xd8JPEG-finto", "image/jpeg")

    assert await storage.scarica(PERCORSO) == b"\xff\xd8JPEG-finto"
    assert storage.oggetti == {PERCORSO: b"\xff\xd8JPEG-finto"}


async def test_storage_finto_elimina_l_oggetto_e_tollera_l_assente() -> None:
    storage = StorageFinto()
    await storage.carica(PERCORSO, b"x", "image/png")

    await storage.elimina(PERCORSO)
    await storage.elimina(PERCORSO)

    assert storage.oggetti == {}


async def test_storage_finto_scaricare_un_assente_e_un_errore_dello_storage() -> None:
    with pytest.raises(ErroreStorage):
        await StorageFinto().scarica(PERCORSO)


async def test_il_client_dei_volantini_lavora_sul_bucket_flyers(httpx2_mock) -> None:
    from spesometro_web.storage import BUCKET_VOLANTINI

    cliente = ClienteSupabaseStorage(BASE, CHIAVE, bucket=BUCKET_VOLANTINI)
    httpx2_mock.add_response(method="POST", url=f"{BASE}/storage/v1/object/flyers/{PERCORSO}")
    httpx2_mock.add_response(
        method="GET",
        url=f"{BASE}/storage/v1/object/authenticated/flyers/{PERCORSO}",
        content=b"pagina",
    )
    httpx2_mock.add_response(method="DELETE", url=f"{BASE}/storage/v1/object/flyers", json=[])

    await cliente.carica(PERCORSO, b"pagina", "image/jpeg")
    assert await cliente.scarica(PERCORSO) == b"pagina"
    await cliente.elimina(PERCORSO)
    assert "flyers" in repr(cliente)
    assert CHIAVE not in repr(cliente)


async def test_l_elenco_distingue_file_e_cartelle_coi_percorsi_interi(httpx2_mock) -> None:
    httpx2_mock.add_response(
        method="POST",
        url=f"{BASE}/storage/v1/object/list/receipts",
        match_headers={"apikey": CHIAVE},
        match_json={
            "prefix": "u/",
            "limit": VOCI_PER_PAGINA,
            "offset": 0,
            "sortBy": {"column": "name", "order": "asc"},
        },
        json=[
            {"name": "cartella", "id": None, "metadata": None},
            {"name": "foto", "id": "1", "metadata": {"size": 3}},
        ],
    )

    assert await _cliente().elenca("u/") == Elenco(file=("u/foto",), cartelle=("u/cartella/",))


@pytest.mark.parametrize("corpo", [{"error": "x"}, [{"nome": "x"}], [{"name": "senza id"}]])
async def test_un_elenco_in_forma_inattesa_e_un_errore(httpx2_mock, corpo: object) -> None:
    httpx2_mock.add_response(json=corpo)

    with pytest.raises(ErroreStorage):
        await _cliente().elenca("u/")


async def test_svuota_toglie_ogni_livello_e_ogni_pagina_e_nient_altro() -> None:
    storage = StorageFinto()
    for i in range(VOCI_PER_PAGINA * 2 + 5):
        await storage.carica(f"u/{i:04}", b"x", "image/png")
        await storage.carica(f"u/job/pagina-{i:04}", b"x", "image/png")
    await storage.carica("u2/altro", b"x", "image/png")

    quanti = 2 * (VOCI_PER_PAGINA * 2 + 5)
    assert await conta_oggetti(storage, "u/") == quanti
    assert await svuota(storage, "u/") == quanti
    assert set(storage.oggetti) == {"u2/altro"}


async def test_svuota_si_ferma_se_gli_oggetti_non_spariscono() -> None:
    class Sordo(StorageFinto):
        async def elimina(self, *percorsi: str) -> None:
            pass

    storage = Sordo()
    await storage.carica("u/a", b"x", "image/png")

    with pytest.raises(ErroreStorage):
        await svuota(storage, "u/")


@pytest.mark.parametrize("prefisso", ["", "/"])
async def test_svuota_non_accetta_un_prefisso_vuoto(prefisso: str) -> None:
    with pytest.raises(ValueError):
        await svuota(StorageFinto(), prefisso)
