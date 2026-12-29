"""Pagina «Come funziona» (rifiniture 06): il grafo vero della lista in Mermaid, la pipeline, i
guardrail; dietro il login; link nel piè di pagina e nel menu."""

from decimal import Decimal

import pytest
from nicegui import ui
from nicegui.testing import User
from spesometro_web import cornice
from spesometro_web.come_funziona import grafo
from spesometro_web.come_funziona.pagina import PERCORSO_COME_FUNZIONA
from spesometro_web.middleware import percorso_pubblico

NODI = {
    "__start__",
    "stima_fabbisogno",
    "genera_lista",
    "confronta_offerte",
    "ottimizza_carrello",
    "approvazione",
    "esporta",
    "scarta",
    "__end__",
}
ARCHI = {
    ("__start__", "stima_fabbisogno"),
    ("stima_fabbisogno", "genera_lista"),
    ("genera_lista", "confronta_offerte"),
    ("confronta_offerte", "ottimizza_carrello"),
    ("ottimizza_carrello", "approvazione"),
    ("approvazione", "esporta"),
    ("approvazione", "genera_lista"),
    ("approvazione", "scarta"),
    ("esporta", "__end__"),
    ("scarta", "__end__"),
}


def test_istantanea_dei_nodi_e_degli_archi_del_grafo_vero() -> None:
    testo = grafo.mermaid_della_lista()

    assert grafo.nodi(testo) == NODI
    assert grafo.archi(testo) == ARCHI


def test_lo_stile_e_quello_di_design_md() -> None:
    testo = grafo.mermaid_della_lista()

    assert "#f2f0ff" not in testo and "#bfb6fc" not in testo  # i viola di LangGraph
    assert "stroke-dasharray" in testo  # nodi della macchina tratteggiati
    assert "class approvazione persona" in testo  # il nodo dove decidi tu, in blu
    assert "#1B3FA6" in testo


def test_la_pagina_e_dietro_il_login() -> None:
    assert not percorso_pubblico(PERCORSO_COME_FUNZIONA)
    assert cornice.COME_FUNZIONA == PERCORSO_COME_FUNZIONA


async def _entra(user: User) -> None:
    await user.open("/login")
    user.find(marker="email").type("a@b.it")
    user.find(marker="password").type("giusta")
    user.find(marker="accedi").click()
    await user.should_see(marker="email-utente")


async def test_senza_login_si_va_al_login(user: User) -> None:
    await user.open(PERCORSO_COME_FUNZIONA)

    await user.should_see(marker="accedi")


async def test_la_pagina_mostra_grafo_pipeline_e_guardrail(user: User) -> None:
    await _entra(user)

    await user.open(PERCORSO_COME_FUNZIONA)

    await user.should_see(marker="grafo-lista")
    await user.should_see(marker="pipeline")
    await user.should_see(marker="guardrail")
    [elemento] = user.find(marker="grafo-lista").elements
    assert isinstance(elemento, ui.mermaid)
    assert "stima_fabbisogno" in elemento.content


@pytest.mark.parametrize("marker", ["link-come-funziona", "menu-come-funziona"])
async def test_i_link_nel_piede_e_nel_menu(user: User, marker: str) -> None:
    await _entra(user)
    await user.open("/lista")

    await user.should_see(marker=marker)


def test_i_guardrail_dicono_i_limiti_in_vigore() -> None:
    from spesometro_core.guardrail import Limiti
    from spesometro_web.come_funziona.testi import guardrail

    limiti = Limiti(Decimal("0.75"), Decimal(8), pagine_giorno=90, scontrini_giorno=4)
    testo = " ".join(guardrail(limiti))

    assert "0,75 $ al giorno per utente" in testo and "Oltre 8,00 $" in testo
    assert "90 pagine di volantino, 4 scontrini e 60 domande" in testo


def test_i_modelli_della_pipeline_vengono_dalla_configurazione() -> None:
    """Code review: nessun modello scritto fisso; quelli in uso arrivano da `mount_ui`."""
    from spesometro_web.come_funziona.testi import ModelliInUso, pipeline

    passi = {p.nome: p.cosa for p in pipeline(ModelliInUso("visione-x", "testo-y", "chat-z"))}

    assert "visione-x" in passi["Scontrino"] and "visione-x" in passi["Offerte"]
    assert "testo-y" in passi["Abbinamento"]
    assert "chat-z" in passi["Chat"]
    generici = " ".join(p.cosa for p in pipeline())
    assert "Haiku" not in generici and "Mistral" not in generici
