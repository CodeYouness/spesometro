"""Loader del golden set e delle predizioni: ogni errore nomina il file e il campo."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ValidationError

from spesometro_eval.modelli import (
    AnnotazioneMatching,
    AnnotazionePagina,
    AnnotazioneScontrino,
    Coppia,
    CoppieMatching,
    PredizionePagina,
    PredizioneScontrino,
    Testata,
    TestataMatching,
)

NOME_TESTATA = "testata.json"
NOME_MANIFEST = "manifest.json"
NOME_COPPIE = "coppie.json"
CARTELLA_SCONTRINI = "scontrini"
CARTELLA_VOLANTINI = "volantini"
CARTELLA_MATCHING = "matching"
COPPIE_ATTESE = 50
"""Coppie «stesso gruppo sì/no» del golden set del matching (ADR 0021)."""


class ErroreGolden(Exception):
    """Un file del golden set o delle predizioni non è valido."""


@dataclass
class GoldenSet:
    testata: Testata
    scontrini: list[tuple[Path, AnnotazioneScontrino]]
    pagine: list[tuple[Path, AnnotazionePagina]] = field(default_factory=list)
    avvisi: list[str] = field(default_factory=list)


@dataclass
class Predizioni:
    scontrini: list[tuple[Path, PredizioneScontrino]] = field(default_factory=list)
    pagine: list[tuple[Path, PredizionePagina]] = field(default_factory=list)


def _leggi[M: BaseModel](percorso: Path, modello: type[M]) -> M:
    try:
        testo = percorso.read_text()
    except OSError as e:
        raise ErroreGolden(f"{percorso}: file non leggibile ({e.strerror})") from e
    try:
        return modello.model_validate_json(testo)
    except ValidationError as e:
        problemi = "; ".join(
            f"campo '{'.'.join(str(p) for p in err['loc']) or '(file)'}': {err['msg']}"
            for err in e.errors()
        )
        raise ErroreGolden(f"{percorso}: {problemi}") from e


def _leggi_tutti[M: BaseModel](
    file: Sequence[Path], modello: type[M], errori: list[str]
) -> list[tuple[Path, M]]:
    """Legge ogni file; quelli non validi finiscono in `errori`, gli altri nel risultato."""
    letti: list[tuple[Path, M]] = []
    for f in file:
        try:
            letti.append((f, _leggi(f, modello)))
        except ErroreGolden as e:
            errori.append(str(e))
    return letti


def _fallisci_se(errori: list[str]) -> None:
    if errori:
        raise ErroreGolden("\n".join(errori))


def carica_golden(golden: Path, data: Path) -> GoldenSet:
    """Carica testata e annotazioni; immagini mancanti e sha256 diversi sono avvisi.

    Se uno o più file non sono validi, l'errore li elenca tutti, ciascuno col suo campo.
    """
    errori: list[str] = []
    testata_file = golden / NOME_TESTATA
    if testata_file.is_file():
        letta = _leggi_tutti([testata_file], Testata, errori)
    else:
        letta = []
        errori.append(f"{testata_file}: testata mancante (servono versione e data)")
    scontrini = _leggi_tutti(
        sorted((golden / CARTELLA_SCONTRINI).glob("*.json")), AnnotazioneScontrino, errori
    )
    pagine = _leggi_tutti(
        sorted((golden / CARTELLA_VOLANTINI).glob("*.json")), AnnotazionePagina, errori
    )
    _fallisci_se(errori)
    testata = letta[0][1]
    avvisi = [
        f"{f}: immagine mancante in {data / a.immagine}"
        for f, a in [*scontrini, *pagine]
        if not (data / a.immagine).is_file()
    ]
    avvisi += [avviso for f, a in pagine for avviso in _controlla_sha256(f, a, data)]
    return GoldenSet(testata, scontrini, pagine, avvisi)


@dataclass
class GoldenMatching:
    testata: TestataMatching
    annotazioni: list[tuple[Path, AnnotazioneMatching]]
    coppie: list[Coppia]

    @property
    def righe(self) -> int:
        return sum(len(a.righe) for _, a in self.annotazioni)


def carica_golden_matching(
    golden: Path,
    scontrini: Sequence[tuple[Path, AnnotazioneScontrino]],
    coppie_attese: int = COPPIE_ATTESE,
) -> GoldenMatching | None:
    """Carica `golden/matching/` e lo confronta con gli scontrini del golden set.

    `None` se la cartella non c'è. Ogni errore nomina file e campo; li elenca tutti.
    """
    cartella = golden / CARTELLA_MATCHING
    if not cartella.is_dir():
        return None
    errori: list[str] = []
    testata = _leggi_obbligatorio(cartella / NOME_TESTATA, TestataMatching, errori)
    file_coppie = cartella / NOME_COPPIE
    coppie = _leggi_obbligatorio(file_coppie, CoppieMatching, errori)
    annotazioni = _leggi_tutti(
        sorted((cartella / CARTELLA_SCONTRINI).glob("*.json")), AnnotazioneMatching, errori
    )
    _fallisci_se(errori)
    assert testata is not None and coppie is not None
    testi = {f.stem: [r.testo_grezzo for r in a.contenuto.righe] for f, a in scontrini}
    for f, annotazione in annotazioni:
        errori += _controlla_righe(f, annotazione, testi.get(f.stem))
    annotati = {f.stem for f, _ in annotazioni}
    errori += [
        f"{f}: manca l'annotazione del matching ({cartella / CARTELLA_SCONTRINI / f.name})"
        for f, _ in scontrini
        if f.stem not in annotati
    ]
    errori += _controlla_gruppi_dei_prodotti(annotazioni)
    errori += _controlla_coppie(file_coppie, coppie.coppie, testi, annotazioni, coppie_attese)
    _fallisci_se(errori)
    return GoldenMatching(testata, annotazioni, coppie.coppie)


def _controlla_righe(
    file: Path, annotazione: AnnotazioneMatching, testi: list[str] | None
) -> list[str]:
    """Una etichetta per riga dello scontrino, con lo stesso `testo_grezzo`."""
    if testi is None:
        return [f"{file}: nessuno scontrino '{file.stem}' nel golden set"]
    errori: list[str] = []
    viste: set[int] = set()
    for e in annotazione.righe:
        if e.riga in viste:
            errori.append(f"{file}: campo 'righe': riga {e.riga} annotata più volte")
        elif e.riga > len(testi):
            errori.append(
                f"{file}: campo 'righe': riga {e.riga} inesistente "
                f"(lo scontrino ha {len(testi)} righe)"
            )
        elif e.testo_grezzo != testi[e.riga - 1]:
            errori.append(
                f"{file}: riga {e.riga}, campo 'testo_grezzo': '{e.testo_grezzo}' diverso "
                f"dallo scontrino ('{testi[e.riga - 1]}')"
            )
        viste.add(e.riga)
    errori += [
        f"{file}: campo 'righe': manca la riga {n} ('{testi[n - 1]}')"
        for n in range(1, len(testi) + 1)
        if n not in viste
    ]
    return errori


def _controlla_gruppi_dei_prodotti(
    annotazioni: Sequence[tuple[Path, AnnotazioneMatching]],
) -> list[str]:
    """Un prodotto appartiene a un solo gruppo, in tutto il golden set."""
    primo: dict[str, tuple[str, Path, int]] = {}
    errori: list[str] = []
    for f, annotazione in annotazioni:
        for e in annotazione.righe:
            if e.prodotto is None or e.gruppo is None:
                continue
            gruppo, file, riga = primo.setdefault(e.prodotto, (e.gruppo, f, e.riga))
            if gruppo != e.gruppo:
                errori.append(
                    f"{f}: riga {e.riga}, campo 'gruppo': il prodotto '{e.prodotto}' ha gruppo "
                    f"'{e.gruppo}', ma in {file} riga {riga} ha gruppo '{gruppo}'"
                )
    return errori


def _controlla_coppie(
    file: Path,
    coppie: Sequence[Coppia],
    testi: dict[str, list[str]],
    annotazioni: Sequence[tuple[Path, AnnotazioneMatching]],
    attese: int,
) -> list[str]:
    """Coppie di righe esistenti, di prodotto, distinte, non ripetute e coerenti coi gruppi."""
    etichette = {(f.stem, e.riga): e for f, a in annotazioni for e in a.righe}
    errori: list[str] = []
    if len(coppie) != attese:
        errori.append(f"{file}: campo 'coppie': {len(coppie)} coppie, ne servono {attese}")
    viste: dict[frozenset[tuple[str, int]], int] = {}
    for n, coppia in enumerate(coppie, start=1):
        gruppi: list[str] = []
        for campo, r in (("a", coppia.a), ("b", coppia.b)):
            righe = testi.get(r.scontrino, [])
            if not 1 <= r.riga <= len(righe):
                errori.append(
                    f"{file}: coppia {n}, campo '{campo}': riga {r.riga} dello scontrino "
                    f"'{r.scontrino}' inesistente"
                )
                continue
            if r.testo_grezzo != righe[r.riga - 1]:
                errori.append(
                    f"{file}: coppia {n}, campo '{campo}.testo_grezzo': '{r.testo_grezzo}' "
                    f"diverso dallo scontrino ('{righe[r.riga - 1]}')"
                )
            e = etichette.get((r.scontrino, r.riga))
            if e is not None and e.non_prodotto:
                errori.append(
                    f"{file}: coppia {n}, campo '{campo}': la riga è «non prodotto», non ha gruppo"
                )
            elif e is not None and e.gruppo is not None:
                gruppi.append(e.gruppo)
        chiave = frozenset(
            {(coppia.a.scontrino, coppia.a.riga), (coppia.b.scontrino, coppia.b.riga)}
        )
        if len(chiave) == 1:
            errori.append(f"{file}: coppia {n}: a e b sono la stessa riga")
        elif chiave in viste:
            errori.append(f"{file}: coppia {n} ripete la coppia {viste[chiave]}")
        viste.setdefault(chiave, n)
        if len(gruppi) == 2 and (gruppi[0] == gruppi[1]) != coppia.stesso_gruppo:
            errori.append(
                f"{file}: coppia {n}, campo 'stesso_gruppo': {str(coppia.stesso_gruppo).lower()}, "
                f"ma le etichette danno i gruppi '{gruppi[0]}' e '{gruppi[1]}'"
            )
    return errori


def _leggi_obbligatorio[M: BaseModel](
    percorso: Path, modello: type[M], errori: list[str]
) -> M | None:
    if not percorso.is_file():
        errori.append(f"{percorso}: file mancante")
        return None
    letti = _leggi_tutti([percorso], modello, errori)
    return letti[0][1] if letti else None


def _trova_manifest(data: Path, immagine: str) -> Path | None:
    """Il `manifest.json` più vicino alla pagina, risalendo fino a `data/`."""
    cartella = (data / immagine).parent
    while True:
        candidato = cartella / NOME_MANIFEST
        if candidato.is_file():
            return candidato
        if cartella == data or cartella == cartella.parent:
            return None
        cartella = cartella.parent


def _sha256_da_manifest(manifest: Path, immagine: str, data: Path) -> str | None:
    """Impronta della pagina secondo il manifest (voci con `cartella` e `pagine[].file`).

    `None` se la pagina non compare; `ErroreGolden` se il manifest non si legge o non ha la forma
    attesa.
    """
    base = PurePosixPath(*manifest.parent.relative_to(data).parts)
    try:
        for voce in json.loads(manifest.read_text()):
            for pagina in voce.get("pagine", []):
                if str(base / voce["cartella"] / pagina["file"]) == immagine:
                    return pagina["sha256"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
        raise ErroreGolden(f"{manifest}: non leggibile come manifest dei volantini") from e
    return None


def _controlla_sha256(file: Path, a: AnnotazionePagina, data: Path) -> list[str]:
    manifest = _trova_manifest(data, a.immagine)
    if manifest is None:
        return [f"{file}: {NOME_MANIFEST} assente, sha256 non verificato"]
    try:
        atteso = _sha256_da_manifest(manifest, a.immagine, data)
    except ErroreGolden:
        return [f"{file}: {manifest} non leggibile, sha256 non verificato"]
    if atteso is None:
        return [f"{file}: {a.immagine} non compare in {manifest}, sha256 non verificato"]
    if atteso != a.sha256:
        return [f"{file}: sha256 diverso da {manifest} (annotazione {a.sha256}, manifest {atteso})"]
    return []


def carica_predizioni(cartella: Path) -> Predizioni:
    """Una predizione di pagina ha `contenuto.offerte`, una di scontrino `contenuto.righe`."""
    if not cartella.is_dir():
        raise ErroreGolden(f"{cartella}: cartella delle predizioni mancante")
    file = sorted(cartella.glob("*.json"))
    errori: list[str] = []
    risultato = Predizioni(
        scontrini=_leggi_tutti([f for f in file if not _e_pagina(f)], PredizioneScontrino, errori),
        pagine=_leggi_tutti([f for f in file if _e_pagina(f)], PredizionePagina, errori),
    )
    _fallisci_se(errori)
    return risultato


def _e_pagina(file: Path) -> bool:
    try:
        contenuto = json.loads(file.read_text()).get("contenuto")
    except (OSError, ValueError, AttributeError):
        return False  # l'errore vero lo darà `_leggi`, nominando il file
    return isinstance(contenuto, dict) and "offerte" in contenuto


def sha256_pagina(data: Path, immagine: str) -> str:
    """Impronta di una pagina: dal file se c'è, altrimenti dal `manifest.json`."""
    file = data / immagine
    if file.is_file():
        return hashlib.sha256(file.read_bytes()).hexdigest()
    manifest = _trova_manifest(data, immagine)
    if manifest is not None:
        atteso = _sha256_da_manifest(manifest, immagine, data)
        if atteso is not None:
            return atteso
    raise ErroreGolden(
        f"{file}: immagine assente e pagina non nel manifest, impossibile ricavare lo sha256"
    )


def scheletro_annotazione(immagine: str) -> str:
    """Annotazione vuota di uno scontrino, da completare a mano."""
    scheletro = {
        "immagine": immagine,
        "contenuto": {
            "catena": "altra",
            "data": None,
            "ora": None,
            "totale": "0",
            "righe": [],
            "sconti_scontrino": [],
        },
    }
    return json.dumps(scheletro, indent=2, ensure_ascii=False) + "\n"


def scheletro_pagina(immagine: str, sha256: str) -> str:
    """Annotazione vuota di una pagina di volantino, da completare a mano."""
    scheletro = {"immagine": immagine, "sha256": sha256, "contenuto": {"offerte": []}}
    return json.dumps(scheletro, indent=2, ensure_ascii=False) + "\n"
