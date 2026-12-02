"""Comando `matching` su Postgres usa e getta con `ProviderFinto` (ticket 20).

Scontrini sintetici, mai righe reali (ADR 0011). I nomi dei file vanno al contrario della data
(`a_dopo` è del 9/11, `b_prima` del 2/11): l'alias nel secondo scontrino dice che il rigioco
segue la data. Le risposte programmate seguono l'ordine del testo grezzo delle righe al modello.
"""

from collections.abc import Callable
from typing import Any

import pytest
from spesometro_core.decisione_matching import Passo
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_eval.cli import main
from spesometro_eval.modelli import PredizioneMatching

PRIMA = [("VUOTO A RENDERE", "1", "0.25"), ("LATTE PS UHT 1L", "1", "1.19")]
DOPO = [("BANANE", "1.250", "2.10"), ("LATTE PS UHT 1L", "2", "2.38")]


def _nuovo(riga: int, nome: str, *, unita_base: str, categoria: str, gruppo: str) -> Any:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": unita_base,
            "categoria": categoria,
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": gruppo, "tipo_durata": "durata_stimata"},
        },
        "confidenza": 0.9,
    }


LATTE = _nuovo(
    1, "Latte UHT", unita_base="L", categoria="latte e panna", gruppo="latte parzialmente scremato"
)
BANANE = _nuovo(1, "Banane", unita_base="kg", categoria="frutta", gruppo="banane")


def _provider() -> ProviderFinto:
    """Due chiamate: il latte nel primo scontrino; nel secondo solo le banane (il latte è
    risolto dall'alias)."""
    return ProviderFinto([risposta_finta({"righe": [LATTE]}), risposta_finta({"righe": [BANANE]})])


def _predizione(golden: Any) -> PredizioneMatching:
    file = golden.predizioni / "claude-haiku-5-5" / "matching" / "rigioco.json"
    return PredizioneMatching.model_validate_json(file.read_text())


def _prepara(golden: Any) -> None:
    golden.scontrino("a_dopo", "2026-11-09", DOPO)
    golden.scontrino("b_prima", "2026-11-02", PRIMA)


@pytest.mark.usefixtures("senza_docker")
def test_in_ordine_di_data_la_stessa_riga_del_secondo_scontrino_e_risolta_per_alias(
    golden: Any, url_server: str, database_del_rigioco: Callable[[], list[str]]
) -> None:
    _prepara(golden)
    provider = _provider()

    assert main(golden.argomenti(url_server), provider=provider) == 0

    predizione = _predizione(golden)
    righe = {(r.scontrino, r.riga): r for r in predizione.righe}
    assert list(righe) == [("b_prima", 1), ("b_prima", 2), ("a_dopo", 1), ("a_dopo", 2)]
    assert righe["b_prima", 1].passo is Passo.NON_PRODOTTO
    assert righe["b_prima", 2].passo is Passo.MODELLO_NUOVO
    assert righe["a_dopo", 1].passo is Passo.MODELLO_NUOVO
    alias = righe["a_dopo", 2]
    assert alias.passo is Passo.ALIAS
    assert (alias.prodotto, alias.gruppo) == (righe["b_prima", 2].prodotto, "g1")
    assert righe["a_dopo", 1].prodotto != alias.prodotto
    # Al modello solo le righe: mai data, ora o totale.
    assert len(provider.chiamate) == 2
    for chiamata in provider.chiamate:
        assert chiamata.immagini == ()
        assert "2026" not in chiamata.prompt and "10.00" not in chiamata.prompt
    assert predizione.modello == "claude-haiku-5-5"
    assert predizione.versione_prompt == "matching-v1"
    assert predizione.costo_usd is not None and predizione.costo_usd > 0
    assert predizione.tempo_s is not None
    # Il database del rigioco non resta sul server.
    assert database_del_rigioco() == []


def test_il_catalogo_parte_vuoto_a_ogni_esecuzione(
    golden: Any, url_server: str, database_del_rigioco: Callable[[], list[str]]
) -> None:
    _prepara(golden)
    assert main(golden.argomenti(url_server), provider=_provider()) == 0
    prima = _predizione(golden)

    # Se il catalogo della prima esecuzione restasse, il latte del primo scontrino andrebbe
    # all'alias e la seconda esecuzione non chiamerebbe il modello allo stesso modo.
    provider = _provider()
    assert main(golden.argomenti(url_server), provider=provider) == 0

    seconda = _predizione(golden)
    assert len(provider.chiamate) == 2
    assert seconda.righe == prima.righe
    assert (seconda.modello, seconda.costo_usd) == (prima.modello, prima.costo_usd)
    assert database_del_rigioco() == []


def test_un_errore_del_servizio_ferma_il_rigioco_senza_predizione_ne_database(
    golden: Any,
    url_server: str,
    database_del_rigioco: Callable[[], list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    import anthropic
    import httpx2

    _prepara(golden)
    errore = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://esempio.test"))

    assert main(golden.argomenti(url_server), provider=ProviderFinto([errore])) == 1

    assert not golden.predizioni.exists()
    assert "APIConnectionError" in capsys.readouterr().err
    assert database_del_rigioco() == []


def test_un_server_spento_da_un_errore_chiaro_senza_password(
    golden: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    _prepara(golden)
    spento = "postgresql://postgres:segreta@127.0.0.1:9/postgres"

    assert main(golden.argomenti(spento), provider=ProviderFinto([])) == 1

    err = capsys.readouterr().err
    assert "non raggiungibile" in err and "README" in err and "segreta" not in err
