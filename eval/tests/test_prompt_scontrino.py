"""Il prompt `scontrino-v2` ha una frase per ogni regola numerata degli scontrini della guida."""

import re
from pathlib import Path

import pytest
from spesometro_core.estrazione_scontrino import PROMPT_SCONTRINO

GUIDA = Path(__file__).parents[1] / "COME_ANNOTARE.md"
REGOLA = re.compile(r"^(?P<numero>\d+)\. (?P<titolo>.+)$", re.MULTILINE)
# Le regole 1 e 2 sono dei volantini; 3-7 sono degli scontrini. Una frase distintiva per regola.
FRASI_DEGLI_SCONTRINI = {
    3: "Lo sconto di riga va sulla riga a cui appartiene",
    4: "Un buono o uno sconto non legato a una riga va in `sconti_scontrino`",
    5: "I resi e i vuoti a rendere sono righe con `prezzo` negativo",
    6: "`data` e `ora` restano `null` se non si leggono",
    7: "Non estrarre dati di pagamento, di carta o di fidelity",
}
# Convenzioni del prompt che nella guida non sono regole numerate.
FRASI_AGGIUNTIVE = [
    "`prezzo` è il totale della riga prima dello sconto",
    "per i prodotti a peso è in kg",
    "per ogni altra insegna è `altra`",
    "in ordine dall'alto in basso, e si sovrappongono",
    "contata una volta sola",
]
FRASE_SCONTI_POSITIVI = (
    "sono sempre positivi, anche se sullo scontrino sono stampati col segno meno"
)
FRASI_AGGIUNTIVE.append(FRASE_SCONTI_POSITIVI)


def _regole_della_guida() -> dict[int, str]:
    sezione = GUIDA.read_text().split("## Regole di annotazione")[1].split("\n## ")[0]
    return {int(m["numero"]): m["titolo"] for m in REGOLA.finditer(sezione)}


def test_la_guida_ha_le_regole_che_il_prompt_copre() -> None:
    """Una regola nuova nella guida fa fallire questo test: va coperta dal prompt (e qui)."""
    numeri = set(_regole_della_guida())

    assert numeri - {1, 2} == set(FRASI_DEGLI_SCONTRINI)


@pytest.mark.parametrize(("numero", "frase"), FRASI_DEGLI_SCONTRINI.items())
def test_ogni_regola_degli_scontrini_ha_la_sua_frase_nel_prompt(numero: int, frase: str) -> None:
    assert frase in PROMPT_SCONTRINO, f"regola {numero} della guida senza frase nel prompt"


@pytest.mark.parametrize("frase", FRASI_AGGIUNTIVE)
def test_le_convenzioni_non_numerate_sono_nel_prompt(frase: str) -> None:
    assert frase in PROMPT_SCONTRINO


def test_la_convenzione_degli_sconti_positivi_e_nella_guida() -> None:
    guida = " ".join(GUIDA.read_text().split())
    assert FRASE_SCONTI_POSITIVI in guida
