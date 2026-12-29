"""Forma del verdetto, tacche e percorsi della cornice (DESIGN.md, ADR 0032)."""

import hashlib
from decimal import Decimal

import pytest
from spesometro_core.verdetto import Etichetta, Verdetto
from spesometro_web import cornice
from spesometro_web.chat.pagina import PERCORSO_CHAT
from spesometro_web.icona import PERCORSO_ICONA
from spesometro_web.lista.pagina import PERCORSO_LISTA
from spesometro_web.magazzino.pagina_magazzino import PERCORSO_MAGAZZINO
from spesometro_web.pagine import HOME
from spesometro_web.preferenze.pagina import PERCORSO_PREFERENZE
from spesometro_web.prezzi.pagina import PERCORSO_PREZZI
from spesometro_web.revisione.pagina import PERCORSO_REVISIONE
from spesometro_web.salvataggio.pagina_caricamento import PERCORSO_CARICAMENTO
from spesometro_web.salvataggio.pagina_elenco import PERCORSO_SCONTRINI
from spesometro_web.stile.verdetto import Segno, Variante, forma_verdetto, tacche
from spesometro_web.volantini.pagina_offerte import PERCORSO_OFFERTE
from spesometro_web.volantini.pagina_volantino import PERCORSO_VOLANTINI


def _verdetto(etichetta: Etichetta, scarto: str | None = None) -> Verdetto:
    return Verdetto(
        etichetta=etichetta,
        scarto=Decimal(scarto) if scarto is not None else None,
        prezzo_confrontato=None,
        prezzo_di_riferimento=None,
        abbinamento_automatico=False,
    )


@pytest.mark.parametrize(
    ("etichetta", "scarto", "parola", "segno", "variante", "testo_scarto"),
    [
        (Etichetta.CONVIENE, "-0.33", "Conviene", Segno.GIU, Variante.CONVIENE, "−33%"),
        (Etichetta.NELLA_NORMA, "-0.03", "Nella norma", Segno.PARI, Variante.NORMA, "−3%"),
        (Etichetta.NON_CONVIENE, "0.12", "Non conviene", Segno.SU, Variante.NON_CONVIENE, "+12%"),
        (
            Etichetta.STORICO_INSUFFICIENTE,
            None,
            "Storico insufficiente",
            Segno.FORSE,
            Variante.STORICO,
            None,
        ),
        (Etichetta.ANOMALO, "-0.8", "Prezzo anomalo", Segno.FORSE, Variante.NON_CONVIENE, None),
        (Etichetta.SERVE_CARTA, None, "Serve la carta", Segno.NESSUNO, Variante.STORICO, None),
    ],
)
def test_forma_del_verdetto(
    etichetta: Etichetta,
    scarto: str | None,
    parola: str,
    segno: Segno,
    variante: Variante,
    testo_scarto: str | None,
) -> None:
    forma = forma_verdetto(_verdetto(etichetta, scarto))
    assert (forma.parola, forma.segno, forma.variante, forma.scarto) == (
        parola,
        segno,
        variante,
        testo_scarto,
    )


def test_ogni_etichetta_ha_una_forma() -> None:
    for etichetta in Etichetta:
        assert forma_verdetto(_verdetto(etichetta)).parola


@pytest.mark.parametrize(("confidenza", "piene"), [("alta", 3), ("media", 2), ("bassa", 1)])
def test_tacche(confidenza: str, piene: int) -> None:
    assert tacche(confidenza) == piene


def test_i_percorsi_della_cornice_sono_quelli_delle_pagine() -> None:
    assert cornice.HOME == HOME
    assert cornice.OFFERTE == PERCORSO_OFFERTE
    assert cornice.LISTA == PERCORSO_LISTA
    assert cornice.MAGAZZINO == PERCORSO_MAGAZZINO
    assert cornice.VOLANTINI == PERCORSO_VOLANTINI
    assert cornice.CHAT == PERCORSO_CHAT
    assert cornice.CARICAMENTO == PERCORSO_CARICAMENTO
    assert cornice.REVISIONE == PERCORSO_REVISIONE
    assert cornice.PREFERENZE == PERCORSO_PREFERENZE
    assert cornice.PREZZI == PERCORSO_PREZZI
    assert cornice.SCONTRINI == PERCORSO_SCONTRINI
    assert cornice.ICONA == PERCORSO_ICONA


@pytest.mark.parametrize(
    ("percorso", "voce", "attiva"),
    [
        ("/", "/", True),
        ("/offerte", "/", False),
        ("/volantini/abc", "/volantini", True),
        ("/volantini", "/volantini", True),
        ("/listaxyz", "/lista", False),
    ],
)
def test_voce_attiva(percorso: str, voce: str, attiva: bool) -> None:
    assert cornice.voce_attiva(percorso, voce) is attiva


def test_il_tema_e_i_font_sono_pubblici_anche_al_login() -> None:
    from spesometro_web.middleware import percorso_pubblico
    from spesometro_web.stile.tema import PERCORSO_STATICO

    assert percorso_pubblico(f"{PERCORSO_STATICO}/scaffale.css")
    assert percorso_pubblico(f"{PERCORSO_STATICO}/fonts/archivo-latin.woff2")
    assert not percorso_pubblico("/stilefinto")


def test_gli_indirizzi_di_css_e_js_portano_l_impronta_del_contenuto() -> None:
    from spesometro_web.stile.tema import CARTELLA_STATICA, PERCORSO_STATICO, indirizzo

    for file in ("scaffale.css", "foto.js"):
        impronta = hashlib.sha256((CARTELLA_STATICA / file).read_bytes()).hexdigest()[:12]
        assert indirizzo(file) == f"{PERCORSO_STATICO}/{file}?v={impronta}"
