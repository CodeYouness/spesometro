"""Il `Job` di matching: accodato dalla conferma, eseguito dal worker (ticket 08).

Postgres usa e getta (con `pg_trgm`), Storage finto, `ProviderFinto` sia per l'estrazione sia
per il modello di testo: caricamento → passo del worker (estrazione) → conferma → passo del
worker (matching). Scontrino sintetico `con_sconto`: le sue righe prodotto vanno al modello in
ordine di testo grezzo (BANANE, LATTE, PASTA, YOGURT); il VUOTO A RENDERE è «non prodotto».
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from spesometro_core.matching_modello import VERSIONE_PROMPT_MATCHING
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import accoda, crea_profilo
from spesometro_web.matching import TIPO_MATCHING
from spesometro_web.salvataggio import conferma as modulo_conferma
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.caricamento import carica_scontrino
from spesometro_web.salvataggio.conferma import Confermata, conferma_bozza
from spesometro_web.salvataggio.letture import job_di_estrazione
from spesometro_web.salvataggio.vista_bozza import scontrino_della_bozza
from spesometro_web.storage import StorageFinto
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

UID = uuid.UUID("11111111-2222-3333-4444-555555555555")
ALTRO = uuid.UUID("66666666-7777-8888-9999-000000000000")
ADESSO = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SINTETICI = Path(__file__).parents[4] / "packages" / "core" / "tests" / "sintetici"

type Fabbrica = async_sessionmaker[AsyncSession]


def _json(nome: str) -> dict[str, Any]:
    return json.loads((SINTETICI / nome).read_text())


def _nuovo(
    riga: int, nome: str, *, unita_base: str, categoria: str, gruppo: str, **altro: Any
) -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": altro.get("unita_di_vendita", "pezzo"),
            "dimensione": None,
            "unita_base": unita_base,
            "categoria": categoria,
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": gruppo, "tipo_durata": "durata_stimata"},
        },
        "confidenza": 0.9,
    }


RISPOSTA_CON_SCONTO = {
    "righe": [
        _nuovo(
            1,
            "Banane",
            unita_base="kg",
            categoria="frutta",
            gruppo="banane",
            unita_di_vendita="peso_variabile",
        ),
        _nuovo(2, "Latte PS UHT", unita_base="L", categoria="latte e panna", gruppo="latte ps"),
        _nuovo(3, "Spaghetti", unita_base="kg", categoria="pasta, riso e cereali", gruppo="pasta"),
        _nuovo(4, "Yogurt", unita_base="kg", categoria="yogurt e dessert", gruppo="yogurt"),
    ]
}


def _worker(fabbrica: Fabbrica, storage: StorageFinto, provider_testo: ProviderFinto) -> Any:
    return crea_worker(
        session_factory=fabbrica,
        storage=storage,
        provider=ProviderFinto([]),
        provider_testo=provider_testo,
        orologio=lambda: ADESSO,
    )


async def _bozza(fabbrica: Fabbrica, storage: StorageFinto) -> uuid.UUID:
    """Un `Job` di estrazione caricato ed estratto: una bozza `da_confermare` di `UID`."""
    await crea_profilo(fabbrica, UID)
    job_id = await carica_scontrino(
        fabbrica,
        storage,
        user_id=UID,
        contenuto=(SINTETICI / "con_sconto.png").read_bytes(),
        content_type="image/png",
    )
    provider = ProviderFinto([risposta_finta(_json("con_sconto.json"))])
    worker = crea_worker(
        session_factory=fabbrica, storage=storage, provider=provider, orologio=lambda: ADESSO
    )
    assert await worker.passo() is True
    return job_id


async def _conferma(fabbrica: Fabbrica, storage: StorageFinto, job_id: uuid.UUID) -> object:
    job = await job_di_estrazione(fabbrica, user_id=UID, job_id=job_id)
    assert job is not None
    return await conferma_bozza(
        fabbrica,
        storage,
        user_id=UID,
        job_id=job_id,
        scontrino=scontrino_della_bozza(job.risultato or {}),
        adesso=ADESSO,
    )


async def _confermato(fabbrica: Fabbrica, storage: StorageFinto) -> uuid.UUID:
    esito = await _conferma(fabbrica, storage, await _bozza(fabbrica, storage))
    assert isinstance(esito, Confermata)
    return esito.receipt_id


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _jobs_di_matching(fabbrica: Fabbrica) -> list[RowMapping]:
    return await _righe(fabbrica, "SELECT * FROM job WHERE tipo = :tipo", tipo=TIPO_MATCHING)


async def _conteggi(fabbrica: Fabbrica) -> tuple[int, int, int]:
    (riga,) = await _righe(
        fabbrica,
        "SELECT (SELECT count(*) FROM product) AS prodotti,"
        " (SELECT count(*) FROM product_group) AS gruppi,"
        " (SELECT count(*) FROM product_alias) AS alias",
    )
    return riga["prodotti"], riga["gruppi"], riga["alias"]


async def test_la_conferma_accoda_un_job_di_matching_pending_con_l_id_del_receipt(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    receipt_id = await _confermato(fabbrica, storage)

    (job,) = await _jobs_di_matching(fabbrica)
    assert job["stato"] == "pending"
    assert job["user_id"] == UID
    assert job["payload"] == {
        "receipt_id": str(receipt_id),
        "righe": len(await _righe(fabbrica, "SELECT id FROM receipt_line")),
    }
    # La conferma non aspetta il matching: nessuna riga è ancora abbinata.
    righe = await _righe(fabbrica, "SELECT product_id, non_prodotto FROM receipt_line")
    assert {(r["product_id"], r["non_prodotto"]) for r in righe} == {(None, False)}


async def test_una_conferma_che_fallisce_non_lascia_ne_receipt_ne_job_di_matching(
    fabbrica: Fabbrica, storage: StorageFinto, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = await _bozza(fabbrica, storage)
    accoda_vera = modulo_conferma.accoda_in_sessione

    async def accoda_poi_fallisce(*args: Any, **kwargs: Any) -> uuid.UUID:
        await accoda_vera(*args, **kwargs)
        raise RuntimeError("guasto dopo l'accodamento")

    monkeypatch.setattr(modulo_conferma, "accoda_in_sessione", accoda_poi_fallisce)

    with pytest.raises(RuntimeError):
        await _conferma(fabbrica, storage, job_id)

    assert await _jobs_di_matching(fabbrica) == []
    assert await _righe(fabbrica, "SELECT id FROM receipt") == []


async def test_dopo_un_passo_del_worker_le_righe_sono_abbinate_e_il_job_e_done(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    receipt_id = await _confermato(fabbrica, storage)
    provider_testo = ProviderFinto([risposta_finta(RISPOSTA_CON_SCONTO)])

    assert await _worker(fabbrica, storage, provider_testo).passo() is True

    righe = {
        r["testo_grezzo"]: r
        for r in await _righe(
            fabbrica,
            "SELECT r.testo_grezzo, r.product_id, r.non_prodotto, p.stato, p.group_id"
            " FROM receipt_line r LEFT JOIN product p ON p.id = r.product_id",
        )
    }
    vuoto = righe.pop("VUOTO A RENDERE")
    assert (vuoto["non_prodotto"], vuoto["product_id"]) == (True, None)
    assert all(r["product_id"] and r["group_id"] for r in righe.values())
    assert {r["stato"] for r in righe.values()} == {"auto"}
    assert await _conteggi(fabbrica) == (4, 4, 4)
    (job,) = await _jobs_di_matching(fabbrica)
    assert job["stato"] == "done"
    assert job["errore"] is None
    risultato = job["risultato"]
    assert risultato["receipt_id"] == str(receipt_id)
    assert risultato["modello"] == "claude-haiku-5-5"
    assert risultato["versione_prompt"] == VERSIONE_PROMPT_MATCHING
    assert float(risultato["costo_usd"]) > 0
    assert risultato["righe_per_passo"] == {
        "non_prodotto": 1,
        "alias": 0,
        "trigrammi": 0,
        "modello_candidati": 0,
        "modello_nuovo": 4,
    }
    assert risultato["righe_non_valide"] == 0
    # Al modello di testo solo righe, senza immagini.
    (chiamata,) = provider_testo.chiamate
    assert chiamata.immagini == ()
    assert "09:12" not in chiamata.prompt
    assert "10.09" not in chiamata.prompt


async def test_un_blocco_non_valido_lascia_le_righe_da_abbinare_e_il_job_e_done(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _confermato(fabbrica, storage)
    # Il blocco perso si richiede in due metà: perse anche quelle.
    provider_testo = ProviderFinto([risposta_finta('{"righe": [')] * 3)

    await _worker(fabbrica, storage, provider_testo).passo()

    (job,) = await _jobs_di_matching(fabbrica)
    assert job["stato"] == "done"
    assert job["risultato"]["righe_non_valide"] == 4
    assert job["risultato"]["motivi_non_valide"] == {"output_non_valido": 4}
    assert job["risultato"]["righe_per_passo"]["non_prodotto"] == 1
    assert await _conteggi(fabbrica) == (0, 0, 0)


async def test_un_errore_di_rete_rimette_il_job_in_coda_senza_scrivere_nel_catalogo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _confermato(fabbrica, storage)
    provider_testo = ProviderFinto([ConnectionError("rete giù")])

    await _worker(fabbrica, storage, provider_testo).passo()

    (job,) = await _jobs_di_matching(fabbrica)
    assert job["stato"] == "pending"
    assert job["tentativi"] == 1
    assert job["errore"] is None
    assert await _conteggi(fabbrica) == (0, 0, 0)


async def test_un_errore_deterministico_fa_fallire_il_job_subito_col_solo_tipo(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    await _confermato(fabbrica, storage)
    provider_testo = ProviderFinto([ValueError("LATTE PS UHT 1L: risposta inattesa")])

    await _worker(fabbrica, storage, provider_testo).passo()

    (job,) = await _jobs_di_matching(fabbrica)
    assert (job["stato"], job["tentativi"], job["errore"]) == ("failed", 1, "ValueError")
    assert await _conteggi(fabbrica) == (0, 0, 0)


async def test_rieseguire_il_matching_dello_stesso_receipt_non_crea_nulla_ne_chiama_il_modello(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    receipt_id = await _confermato(fabbrica, storage)
    await _worker(fabbrica, storage, ProviderFinto([risposta_finta(RISPOSTA_CON_SCONTO)])).passo()
    secondo = await accoda(
        fabbrica, user_id=UID, tipo=TIPO_MATCHING, payload={"receipt_id": str(receipt_id)}
    )
    provider_testo = ProviderFinto([])

    assert await _worker(fabbrica, storage, provider_testo).passo() is True

    assert provider_testo.chiamate == []
    assert await _conteggi(fabbrica) == (4, 4, 4)
    (job,) = await _righe(fabbrica, "SELECT * FROM job WHERE id = :id", id=secondo)
    assert job["stato"] == "done"
    assert set(job["risultato"]["righe_per_passo"].values()) == {0}
    assert job["risultato"]["costo_usd"] == "0"


async def test_un_job_che_punta_al_receipt_di_un_altro_utente_non_scrive_nulla(
    fabbrica: Fabbrica, storage: StorageFinto
) -> None:
    receipt_id = await _confermato(fabbrica, storage)
    # Il `Job` di matching vero di UID resta in coda: qui si esegue solo quello di ALTRO.
    async with fabbrica() as session, session.begin():
        await session.execute(text("DELETE FROM job WHERE tipo = :tipo"), {"tipo": TIPO_MATCHING})
    await crea_profilo(fabbrica, ALTRO)
    job_id = await accoda(
        fabbrica, user_id=ALTRO, tipo=TIPO_MATCHING, payload={"receipt_id": str(receipt_id)}
    )
    provider_testo = ProviderFinto([])

    await _worker(fabbrica, storage, provider_testo).passo()

    assert provider_testo.chiamate == []
    assert await _conteggi(fabbrica) == (0, 0, 0)
    righe = await _righe(fabbrica, "SELECT product_id, non_prodotto FROM receipt_line")
    assert {(r["product_id"], r["non_prodotto"]) for r in righe} == {(None, False)}
    (job,) = await _righe(fabbrica, "SELECT stato, errore FROM job WHERE id = :id", id=job_id)
    assert job["stato"] == "failed"
    assert "Receipt" in job["errore"]
