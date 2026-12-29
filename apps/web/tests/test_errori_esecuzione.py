"""Errori dell'estrazione, senza database: la decisione (fallisci subito o rimetti in coda), il
testo di `errore` e il `risultato` del fallimento (ticket 09); la chiave naturale e il `risultato`
del doppione (ticket 10).

Gli errori tipizzati sono quelli veri di `core`; gli errori dell'SDK sono costruiti a mano.
"""

import asyncio
import io
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import anthropic
import httpx2
import pytest
from PIL import Image
from spesometro_core.errori_estrazione import (
    OutputNonValido,
    RifiutoDelModello,
    RispostaTroncata,
    Violazione,
)
from spesometro_core.estrazione_scontrino import VERSIONE_PROMPT, estrai_scontrino
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_core.riduzione_immagine import ErroreImmagine, ErroreScontrinoTroppoLungo
from spesometro_core.scontrino import Scontrino
from spesometro_db import JobPreso
from spesometro_web.salvataggio.esecuzione import (
    ChiaveNaturale,
    Decisione,
    chiave_naturale,
    esegui_estrazione,
    fallimento_di,
    risultato_duplicata,
)
from spesometro_web.storage import ErroreStorage, StorageFinto

COSTO = Decimal("0.0042")
RICHIESTA = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _tipizzati() -> list[Exception]:
    comuni = {"json_grezzo": {"catena": "lidl"}, "costo_usd": COSTO, "tentativi": 2}
    return [
        OutputNonValido((Violazione("totale", "decimal_parsing"),), **comuni),
        RifiutoDelModello(**comuni),
        RispostaTroncata(**comuni),
    ]


@pytest.mark.parametrize("errore", _tipizzati(), ids=lambda e: type(e).__name__)
def test_un_errore_tipizzato_fallisce_subito(errore: Exception) -> None:
    assert fallimento_di(errore).decisione is Decisione.FALLISCI_SUBITO


@pytest.mark.parametrize(
    "errore",
    [
        ErroreImmagine("il file non è un'immagine riconoscibile"),
        ErroreScontrinoTroppoLungo("scontrino troppo lungo (oltre 8 fette): caricalo in due parti"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_un_errore_d_immagine_fallisce_subito(errore: Exception) -> None:
    assert fallimento_di(errore).decisione is Decisione.FALLISCI_SUBITO


def _passeggeri() -> list[Exception]:
    return [
        anthropic.APIConnectionError(request=RICHIESTA),
        anthropic.RateLimitError(
            "Rate limited", response=httpx2.Response(429, request=RICHIESTA), body=None
        ),
        ErroreStorage("Storage: scarica non riuscita (HTTP 503)"),
    ]


@pytest.mark.parametrize("errore", _passeggeri(), ids=lambda e: type(e).__name__)
def test_un_errore_passeggero_rimette_in_coda(errore: Exception) -> None:
    assert fallimento_di(errore).decisione is Decisione.RIMETTI_IN_CODA


def _risposta(stato: int) -> anthropic.APIStatusError:
    return anthropic.APIStatusError(
        "risposta", response=httpx2.Response(stato, request=RICHIESTA), body=None
    )


@pytest.mark.parametrize("stato", [400, 413, 422])
def test_una_richiesta_sbagliata_in_se_fallisce_subito(stato: int) -> None:
    fallimento = fallimento_di(_risposta(stato))

    assert fallimento.decisione is Decisione.FALLISCI_SUBITO
    assert fallimento.errore == "APIStatusError"  # solo il tipo, mai il messaggio


@pytest.mark.parametrize("stato", [401, 402, 403, 404, 408, 409, 425, 429, 500, 503, 529])
def test_una_risposta_che_non_dipende_dalla_richiesta_rimette_in_coda(stato: int) -> None:
    assert fallimento_di(_risposta(stato)).decisione is Decisione.RIMETTI_IN_CODA


# --- Testo di `errore` e `risultato` del fallimento --------------------------------------


def test_l_errore_tipizzato_porta_tipo_campi_e_costo_mai_i_valori() -> None:
    errore = OutputNonValido(
        (Violazione("righe.0.prezzo", "decimal_parsing"),),
        json_grezzo={"catena": "lidl", "righe": [{"prezzo": "due euro"}]},
        costo_usd=COSTO,
        tentativi=2,
    )

    fallimento = fallimento_di(errore)

    assert fallimento.errore == (
        "OutputNonValido: output del modello non valido (1 violazioni): "
        "righe.0.prezzo: decimal_parsing"
    )
    assert fallimento.risultato == {"costo_usd": "0.0042", "tentativi": 2}


def test_il_rifiuto_porta_il_tipo_e_il_costo() -> None:
    errore = RifiutoDelModello(json_grezzo=None, costo_usd=COSTO, tentativi=1)

    fallimento = fallimento_di(errore)

    assert fallimento.errore == "RifiutoDelModello: il modello ha rifiutato l'estrazione"
    assert fallimento.risultato == {"costo_usd": "0.0042", "tentativi": 1}


def test_l_errore_d_immagine_porta_il_tipo_e_nessun_costo() -> None:
    fallimento = fallimento_di(ErroreImmagine("il file non è un'immagine riconoscibile"))

    assert fallimento.errore == "ErroreImmagine: il file non è un'immagine riconoscibile"
    assert fallimento.risultato is None


def test_l_errore_passeggero_porta_solo_il_tipo() -> None:
    # Il messaggio di un errore qualunque può portare di tutto: in `errore` va solo il tipo.
    fallimento = fallimento_di(RuntimeError("LATTE PS UHT 1L 2,58"))

    assert fallimento.errore == "RuntimeError"
    assert fallimento.risultato is None


# --- `CancelledError`: non è un errore del `Job` ----------------------------------------------


class _ProviderCancellato:
    modello = "claude-haiku-5-5"

    async def genera(self, *args: object, **kwargs: object) -> object:
        raise asyncio.CancelledError


def _nessun_database() -> object:
    raise AssertionError("una cancellazione non deve toccare il Job")


async def test_la_cancellazione_sale_senza_toccare_il_job_ne_l_originale() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(buffer, format="PNG")
    storage = StorageFinto()
    storage.oggetti["utente/job"] = buffer.getvalue()
    job = JobPreso(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        tipo="estrazione_scontrino",
        payload={"percorso": "utente/job"},
        tentativi=1,
    )

    with pytest.raises(asyncio.CancelledError):
        await esegui_estrazione(
            job,
            session_factory=_nessun_database,  # type: ignore[arg-type]
            storage=storage,
            provider=_ProviderCancellato(),  # type: ignore[arg-type]
            orologio=lambda: datetime(2026, 11, 25, 12, 0, tzinfo=UTC),
        )

    assert "utente/job" in storage.oggetti


# --- Chiave naturale e `risultato` del doppione (ticket 10) ----------------------------------


def _scontrino(**campi: object) -> Scontrino:
    base: dict[str, object] = {
        "catena": "lidl",
        "data": "2026-11-02",
        "ora": "18:45",
        "totale": "11.40",
        "righe": [{"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "11.40"}],
    }
    return Scontrino.model_validate(base | campi)


def test_la_chiave_naturale_unisce_data_e_ora_senza_fuso() -> None:
    assert chiave_naturale(_scontrino()) == ChiaveNaturale(
        catena="lidl", data_ora=datetime(2026, 11, 2, 18, 45), totale=Decimal("11.40")
    )


@pytest.mark.parametrize("mancante", ["data", "ora"])
def test_senza_data_o_senza_ora_non_c_e_chiave_naturale(mancante: str) -> None:
    assert chiave_naturale(_scontrino(**{mancante: None})) is None


async def test_il_risultato_del_doppione_porta_il_receipt_gia_salvato_e_l_estrazione() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(buffer, format="PNG")
    provider = ProviderFinto([risposta_finta(_scontrino().model_dump(mode="json"))])
    esito = await estrai_scontrino(provider, buffer.getvalue())
    receipt_id = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

    risultato = risultato_duplicata(esito, receipt_id)

    assert risultato["esito"] == "duplicata"
    assert risultato["receipt_id"] == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    assert risultato["modello"] == "claude-haiku-5-5"
    assert risultato["versione_prompt"] == VERSIONE_PROMPT
    assert risultato["tentativi"] == 1
    assert Decimal(risultato["costo_usd"]) > 0
    assert risultato["estrazione_grezza"]["totale"] == "11.40"
    json.dumps(risultato)  # va in una colonna JSONB così com'è
