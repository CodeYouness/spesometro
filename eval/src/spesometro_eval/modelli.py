"""Formato dei file del golden set e delle predizioni salvate."""

from datetime import date
from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from spesometro_core import PaginaVolantino, Scontrino
from spesometro_core.estrazione_pagina_volantino import MotivoScarto


class _Formato(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Testata(_Formato):
    """`testata.json`: versione e data del golden set, citate da ogni report."""

    versione: str = Field(min_length=1)
    data: date
    limiti: list[str] = Field(default_factory=list)


class _DatiPredizione(_Formato):
    """Campi comuni a ogni predizione: chi l'ha prodotta, con quale prompt, a che costo."""

    modello: str = Field(min_length=1)
    versione_prompt: str = Field(min_length=1)
    costo_usd: Decimal | None = None
    tempo_s: float | None = None


class AnnotazioneScontrino(_Formato):
    immagine: str = Field(min_length=1)
    """Percorso relativo dentro `data/`."""
    contenuto: Scontrino


class PredizioneScontrino(AnnotazioneScontrino, _DatiPredizione):
    """Un'annotazione più modello, versione del prompt, costo e tempo."""


class AnnotazionePagina(_Formato):
    """Una pagina di volantino annotata per intero (ADR 0015)."""

    immagine: str = Field(min_length=1)
    """Percorso relativo dentro `data/`."""
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    """Impronta della pagina, confrontata con `manifest.json` quando i dati sono presenti."""
    contenuto: PaginaVolantino


ETICHETTA = r"^[a-z0-9]+(-[a-z0-9]+)*$"
"""Etichetta di prodotto o di gruppo: minuscole, cifre e trattini (`latte-ps-uht-1l`)."""


class TestataMatching(Testata):
    """`matching/testata.json`: versione propria del golden set del matching (ADR 0021)."""

    precompilato: bool
    """Vero finché le etichette proposte da un modello non sono state verificate a mano."""


class EtichettaRiga(_Formato):
    """Prodotto e gruppo attesi per una riga di scontrino, oppure «non prodotto»."""

    riga: int = Field(ge=1)
    """Posizione della riga nello scontrino, contando da 1."""
    testo_grezzo: str = Field(min_length=1)
    """Ripetuto dallo scontrino: un disallineamento viene segnalato."""
    prodotto: str | None = Field(default=None, pattern=ETICHETTA)
    gruppo: str | None = Field(default=None, pattern=ETICHETTA)
    non_prodotto: bool = False
    dubbio: str | None = Field(default=None, min_length=1)
    """Perché l'etichetta è incerta: da verificare per prima."""

    @model_validator(mode="after")
    def _prodotto_e_gruppo_oppure_non_prodotto(self) -> Self:
        if self.non_prodotto and (self.prodotto or self.gruppo):
            raise ValueError("una riga «non prodotto» non ha prodotto né gruppo")
        if not self.non_prodotto and not (self.prodotto and self.gruppo):
            raise ValueError("servono prodotto e gruppo, oppure non_prodotto")
        return self


class AnnotazioneMatching(_Formato):
    """Le etichette di uno scontrino del golden set; il file ha lo stesso nome dello scontrino."""

    righe: list[EtichettaRiga]


class RiferimentoRiga(_Formato):
    scontrino: str = Field(min_length=1)
    """Nome del file dello scontrino, senza `.json`."""
    riga: int = Field(ge=1)
    testo_grezzo: str = Field(min_length=1)


class Coppia(_Formato):
    a: RiferimentoRiga
    b: RiferimentoRiga
    stesso_gruppo: bool
    dubbio: str | None = Field(default=None, min_length=1)


class CoppieMatching(_Formato):
    coppie: list[Coppia]


class PredizionePagina(AnnotazionePagina, _DatiPredizione):
    """Un'annotazione di pagina più modello, versione del prompt, costo e tempo."""

    scartate_per_motivo: dict[MotivoScarto, int] = Field(default_factory=dict)
    """Offerte scartate dall'estrazione, per motivo (ADR 0018). Vuoto se non ce ne sono o se la
    predizione è precedente a questo campo."""
