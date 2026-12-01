import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_eval.caricamento import carica_predizioni
from spesometro_eval.cli import main

CONTENUTO: dict[str, Any] = {
    "catena": "lidl",
    "data": "2026-11-02",
    "totale": "3.50",
    "righe": [{"testo_grezzo": "LATTE UHT 1L", "quantita": "2", "prezzo": "3.50"}],
}


def scrivi(percorso: Path, dati: dict[str, Any]) -> None:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(json.dumps(dati))


class Cartelle:
    def __init__(self, base: Path) -> None:
        self.golden = base / "golden"
        self.data = base / "data"
        self.predizioni = base / "predizioni"
        self.reports = base / "reports"

    def testata(self) -> None:
        scrivi(self.golden / "testata.json", {"versione": "1", "data": "2026-11-25"})

    def annotazione(self, nome: str) -> None:
        dati = {"immagine": f"scontrini/{nome}.jpg", "contenuto": CONTENUTO}
        scrivi(self.golden / "scontrini" / f"{nome}.json", dati)

    def report(self) -> str:
        (file,) = self.reports.glob("*.md")
        return file.read_text()


def errore_servizio() -> Exception:
    import anthropic
    import httpx2

    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://esempio.test"))


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def cartelle(tmp_path: Path) -> Cartelle:
    c = Cartelle(tmp_path)
    c.testata()
    return c


def prepara(cartelle: Cartelle, *nomi: str) -> None:
    for nome in nomi:
        cartelle.annotazione(nome)
        percorso = cartelle.data / "scontrini" / f"{nome}.jpg"
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_bytes(jpeg())


def argomenti(cartelle: Cartelle, *extra: str) -> list[str]:
    return [
        "estrai",
        "--golden",
        str(cartelle.golden),
        "--data",
        str(cartelle.data),
        "--out",
        str(cartelle.predizioni),
        *extra,
    ]


def test_le_predizioni_scritte_vengono_rilette_dal_report(cartelle: Cartelle) -> None:
    prepara(cartelle, "s1", "s2")
    finto = ProviderFinto([risposta_finta(CONTENUTO), risposta_finta(CONTENUTO)])

    assert main(argomenti(cartelle), provider=finto) == 0

    cartella = cartelle.predizioni / "claude-haiku-5-5"
    letto = carica_predizioni(cartella)
    assert sorted(f.name for f, _ in letto.scontrini) == ["s1.json", "s2.json"]
    _, p = letto.scontrini[0]
    assert p.immagine == "scontrini/s1.jpg"
    assert p.modello == "claude-haiku-5-5"
    assert p.versione_prompt == "scontrino-v2"
    assert p.costo_usd is not None and p.costo_usd > 0
    assert p.tempo_s is not None
    assert len(finto.chiamate) == 2


def test_il_report_legge_la_cartella_del_modello(cartelle: Cartelle) -> None:
    prepara(cartelle, "s1")
    main(argomenti(cartelle), provider=ProviderFinto([risposta_finta(CONTENUTO)]))

    codice = main(
        [
            "report",
            "--golden",
            str(cartelle.golden),
            "--data",
            str(cartelle.data),
            "--predizioni",
            str(cartelle.predizioni / "claude-haiku-5-5"),
            "--out",
            str(cartelle.reports),
        ]
    )

    assert codice == 0
    assert "claude-haiku-5-5 (prompt scontrino-v2)" in cartelle.report()


def test_un_estrazione_fallita_non_lascia_file_e_il_comando_prosegue(
    cartelle: Cartelle, capsys: pytest.CaptureFixture[str]
) -> None:
    prepara(cartelle, "s1", "s2", "s3")
    finto = ProviderFinto([risposta_finta("{rotto"), errore_servizio(), risposta_finta(CONTENUTO)])

    assert main(argomenti(cartelle), provider=finto) == 0

    cartella = cartelle.predizioni / "claude-haiku-5-5"
    assert [f.name for f in cartella.glob("*.json")] == ["s3.json"]
    err = capsys.readouterr().err
    assert "s1" in err and "s2" in err and "ERRORE" in err


def test_tutte_le_estrazioni_girano_nello_stesso_event_loop(cartelle: Cartelle) -> None:
    # I client asincroni dei provider tengono connessioni legate al loop: un loop per
    # scontrino le lascia orfane ("Event loop is closed" dal secondo scontrino in poi).
    import asyncio

    cicli: list[asyncio.AbstractEventLoop] = []

    class Spia(ProviderFinto):
        async def genera(self, *args: Any, **kwargs: Any) -> Any:
            cicli.append(asyncio.get_running_loop())
            return await super().genera(*args, **kwargs)

    prepara(cartelle, "s1", "s2")

    main(
        argomenti(cartelle),
        provider=Spia([risposta_finta(CONTENUTO), risposta_finta(CONTENUTO)]),
    )

    assert len(cicli) == 2 and cicli[0] is cicli[1]


def test_immagine_mancante_e_saltata(
    cartelle: Cartelle, capsys: pytest.CaptureFixture[str]
) -> None:
    cartelle.annotazione("s1")
    assert main(argomenti(cartelle), provider=ProviderFinto([])) == 0
    assert not cartelle.predizioni.exists()
    assert "s1" in capsys.readouterr().err


def test_percorso_predefinito_dentro_data() -> None:
    from spesometro_eval.cli import DATA, PREDIZIONI

    assert PREDIZIONI.parent == DATA


def test_un_errore_imprevisto_non_viene_inghiottito(cartelle: Cartelle) -> None:
    prepara(cartelle, "s1")

    with pytest.raises(RuntimeError):
        main(argomenti(cartelle), provider=ProviderFinto([RuntimeError("bug")]))


def test_immagine_non_valida_e_saltata(
    cartelle: Cartelle, capsys: pytest.CaptureFixture[str]
) -> None:
    prepara(cartelle, "s1")
    (cartelle.data / "scontrini" / "s1.jpg").write_bytes(b"non un'immagine")

    assert main(argomenti(cartelle), provider=ProviderFinto([])) == 0

    assert "ErroreImmagine" in capsys.readouterr().err


def test_un_estrazione_fallita_toglie_la_predizione_di_una_corsa_precedente(
    cartelle: Cartelle,
) -> None:
    prepara(cartelle, "s1", "s2")
    main(
        argomenti(cartelle),
        provider=ProviderFinto([risposta_finta(CONTENUTO), risposta_finta(CONTENUTO)]),
    )
    cartella = cartelle.predizioni / "claude-haiku-5-5"
    assert sorted(f.name for f in cartella.glob("*.json")) == ["s1.json", "s2.json"]

    main(
        argomenti(cartelle),
        provider=ProviderFinto([errore_servizio(), risposta_finta(CONTENUTO)]),
    )

    assert [f.name for f in cartella.glob("*.json")] == ["s2.json"]
