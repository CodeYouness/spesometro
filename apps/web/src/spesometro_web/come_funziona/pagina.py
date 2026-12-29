"""Pagina `/come-funziona` (rifiniture 06): dietro il login (non in `PERCORSI_PUBBLICI`).

Selettori: `pipeline`, `passo-<n>`, `grafo-lista`, `guardrail`.
"""

from nicegui import ui
from spesometro_core.guardrail import LIMITI_DEFAULT, Limiti
from starlette.responses import RedirectResponse

from spesometro_web.come_funziona import testi
from spesometro_web.come_funziona.grafo import CONFIGURAZIONE, mermaid_della_lista
from spesometro_web.cornice import COME_FUNZIONA, cornice
from spesometro_web.sessione import utente_corrente_id
from spesometro_web.stile.componenti import etichetta, titolo, titolo_sezione

PERCORSO_COME_FUNZIONA = COME_FUNZIONA


def registra(*, modelli: testi.ModelliInUso | None = None, limiti: Limiti = LIMITI_DEFAULT) -> None:
    """`modelli`: quelli configurati, nominati nella pipeline; `None`, testi generici. `limiti`:
    quelli in vigore, scritti tra i guardrail."""
    passi = testi.pipeline(modelli or testi.ModelliInUso())

    @ui.page(PERCORSO_COME_FUNZIONA)
    def come_funziona() -> RedirectResponse | None:
        user_id = utente_corrente_id()
        if user_id is None:
            return RedirectResponse("/login")
        cornice(user_id)
        titolo(testi.TITOLO)
        ui.label(testi.INTRO).classes("sc-prosa")

        with ui.column().classes("sc-registro w-full gap-0").mark("pipeline"):
            for n, passo in enumerate(passi, start=1):
                with ui.element("div").classes("sc-registro-riga sc-passo").mark(f"passo-{n}"):
                    with ui.column().classes("gap-0"):
                        ui.label(f"{n}. {passo.nome}").classes("font-medium")
                        etichetta(passo.chi)
                    ui.label(passo.cosa).classes("sc-secondario")

        titolo_sezione(testi.TITOLO_GRAFO)
        with ui.element("div").classes("sc-carta sc-grafo w-full"):
            ui.mermaid(mermaid_della_lista(), config=CONFIGURAZIONE).mark("grafo-lista")
        ui.label(testi.NOTA_GRAFO).classes("sc-prosa sc-secondario")

        titolo_sezione(testi.TITOLO_GUARDRAIL)
        with ui.column().classes("sc-prosa gap-2").mark("guardrail"):
            for frase in testi.guardrail(limiti):
                ui.label(frase)
        return None
