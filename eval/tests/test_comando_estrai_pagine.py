import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pydantic import ValidationError
from spesometro_core.estrazione_pagina_volantino import MotivoScarto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_eval.caricamento import carica_predizioni
from spesometro_eval.cli import main
from spesometro_eval.modelli import PredizionePagina

MODELLO = "claude-haiku-5-5"
IMMAGINE = "raw/volantini/lidl/2026-11-01_2026-12-31_abc/page_001.webp"
OFFERTA = {"testo_grezzo": "Latte UHT 1L", "prezzo_confezione": "1.29", "condizione": "nessuna"}
OFFERTA_ROTTA = {"testo_grezzo": "Pane", "condizione": "nessuna"}  # manca il prezzo
SCONTRINO: dict[str, Any] = {
    "catena": "lidl",
    "data": "2026-11-02",
    "totale": "3.50",
    "righe": [{"testo_grezzo": "LATTE UHT 1L", "quantita": "2", "prezzo": "3.50"}],
}


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(buffer, "JPEG")
    return buffer.getvalue()


def scrivi(percorso: Path, dati: dict[str, Any]) -> None:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(json.dumps(dati))


class Cartelle:
    def __init__(self, base: Path) -> None:
        self.golden = base / "golden"
        self.data = base / "data"
        self.predizioni = base / "predizioni"
        self.reports = base / "reports"
        scrivi(self.golden / "testata.json", {"versione": "1", "data": "2026-11-25"})

    def scontrino(self, nome: str) -> None:
        dati = {"immagine": f"scontrini/{nome}.jpg", "contenuto": SCONTRINO}
        scrivi(self.golden / "scontrini" / f"{nome}.json", dati)
        percorso = self.data / "scontrini" / f"{nome}.jpg"
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_bytes(jpeg())

    def pagina(self, nome: str) -> None:
        immagine = IMMAGINE.replace("page_001", nome)
        pixel = jpeg()
        dati = {
            "immagine": immagine,
            "sha256": hashlib.sha256(pixel).hexdigest(),
            "contenuto": {"offerte": [OFFERTA]},
        }
        scrivi(self.golden / "volantini" / f"{nome}.json", dati)
        percorso = self.data / immagine
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_bytes(pixel)

    def cartella_modello(self) -> Path:
        return self.predizioni / MODELLO

    def nomi(self) -> list[str]:
        return sorted(f.name for f in self.cartella_modello().glob("*.json"))


def argomenti(c: Cartelle, *extra: str) -> list[str]:
    return [
        "estrai",
        "--golden",
        str(c.golden),
        "--data",
        str(c.data),
        "--out",
        str(c.predizioni),
        *extra,
    ]


def pagina_finta(*offerte: dict[str, Any]) -> Any:
    return risposta_finta({"offerte": list(offerte)})


@pytest.fixture
def cartelle(tmp_path: Path) -> Cartelle:
    return Cartelle(tmp_path)


def test_tipo_pagine_scrive_le_pagine_col_conteggio_delle_scartate_e_non_tocca_gli_scontrini(
    cartelle: Cartelle,
) -> None:
    cartelle.scontrino("s1")
    cartelle.pagina("page_001")
    finto = ProviderFinto([pagina_finta(OFFERTA, OFFERTA_ROTTA)])

    assert main(argomenti(cartelle, "--tipo", "pagine"), provider=finto) == 0

    assert cartelle.nomi() == ["page_001.json"]
    (_, p) = carica_predizioni(cartelle.cartella_modello()).pagine[0]
    assert p.scartate_per_motivo == {"non_valida": 1}
    assert [o.testo_grezzo for o in p.contenuto.offerte] == ["Latte UHT 1L"]
    assert p.versione_prompt == "volantino-v2"
    assert len(finto.chiamate) == 1


def test_tipo_scontrini_non_estrae_le_pagine(cartelle: Cartelle) -> None:
    cartelle.scontrino("s1")
    cartelle.pagina("page_001")
    finto = ProviderFinto([risposta_finta(SCONTRINO)])

    assert main(argomenti(cartelle, "--tipo", "scontrini"), provider=finto) == 0

    assert cartelle.nomi() == ["s1.json"]


def test_tutti_e_il_default_estrae_scontrini_e_pagine(cartelle: Cartelle) -> None:
    cartelle.scontrino("s1")
    cartelle.pagina("page_001")
    finto = ProviderFinto([risposta_finta(SCONTRINO), pagina_finta(OFFERTA)])

    assert main(argomenti(cartelle), provider=finto) == 0

    assert cartelle.nomi() == ["page_001.json", "s1.json"]
    letto = carica_predizioni(cartelle.cartella_modello())
    assert len(letto.scontrini) == 1 and len(letto.pagine) == 1


def test_una_pagina_fallita_non_lascia_predizioni_e_il_comando_prosegue(
    cartelle: Cartelle, capsys: pytest.CaptureFixture[str]
) -> None:
    cartelle.pagina("page_001")
    cartelle.pagina("page_002")
    main(
        argomenti(cartelle, "--tipo", "pagine"),
        provider=ProviderFinto([pagina_finta(OFFERTA), pagina_finta(OFFERTA)]),
    )
    assert cartelle.nomi() == ["page_001.json", "page_002.json"]

    codice = main(
        argomenti(cartelle, "--tipo", "pagine"),
        provider=ProviderFinto([risposta_finta("{rotto"), pagina_finta(OFFERTA)]),
    )

    assert codice == 0
    assert cartelle.nomi() == ["page_002.json"]
    err = capsys.readouterr().err
    assert "ERRORE" in err and "page_001" in err


def test_una_predizione_di_pagina_senza_il_campo_nuovo_si_carica(cartelle: Cartelle) -> None:
    vecchia = {
        "immagine": IMMAGINE,
        "sha256": "a" * 64,
        "contenuto": {"offerte": [OFFERTA]},
        "modello": "m",
        "versione_prompt": "volantino-v2",
    }
    scrivi(cartelle.predizioni / "m" / "p.json", vecchia)

    (_, p) = carica_predizioni(cartelle.predizioni / "m").pagine[0]

    assert p.scartate_per_motivo == {}


def test_i_motivi_di_scarto_salvati_si_leggono_come_enum_e_un_motivo_ignoto_e_rifiutato(
    cartelle: Cartelle,
) -> None:
    salvata = {
        "immagine": IMMAGINE,
        "sha256": "a" * 64,
        "contenuto": {"offerte": [OFFERTA]},
        "modello": "m",
        "versione_prompt": "volantino-v2",
        "scartate_per_motivo": {"prezzi_incoerenti": 2},
    }
    scrivi(cartelle.predizioni / "m" / "p.json", salvata)

    (_, p) = carica_predizioni(cartelle.predizioni / "m").pagine[0]

    assert p.scartate_per_motivo == {MotivoScarto.PREZZI_INCOERENTI: 2}
    assert all(type(motivo) is MotivoScarto for motivo in p.scartate_per_motivo)
    with pytest.raises(ValidationError):
        PredizionePagina.model_validate(salvata | {"scartate_per_motivo": {"inventato": 1}})


def test_il_report_mostra_il_totale_delle_scartate_per_motivo(cartelle: Cartelle) -> None:
    cartelle.pagina("page_001")
    cartelle.pagina("page_002")
    main(
        argomenti(cartelle, "--tipo", "pagine"),
        provider=ProviderFinto(
            [pagina_finta(OFFERTA, OFFERTA_ROTTA), pagina_finta(OFFERTA, OFFERTA_ROTTA)]
        ),
    )

    codice = main(
        [
            "report",
            "--golden",
            str(cartelle.golden),
            "--data",
            str(cartelle.data),
            "--predizioni",
            str(cartelle.cartella_modello()),
            "--out",
            str(cartelle.reports),
        ]
    )

    assert codice == 0
    (file,) = cartelle.reports.glob("*.md")
    assert "Offerte scartate: 2 (non_valida: 2)" in file.read_text()
