# 07: Pagina `/preferenze` minima

**Status:** done
**Blocked by:** 04
**Stima:** 2 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Pagine) · user story 1, 4, 5, 6, 9, 14
**Tocca:** `apps/web/src/spesometro_web/preferenze/` (nuovo), `packages/db/src/spesometro_db/profilo.py` o modulo nuovo; test

**What to build:** catena abituale (con la dedotta mostrata), carte fedeltà, soglia di viaggio, numero massimo di negozi (1–3), esclusioni, sconto minimo e budget della scorta extra; salvataggio validato, link da home e `/lista`. Primo taglio se si va lunghi.

- [x] Lettura e salvataggio filtrati per utente, validazione dei valori.
- [x] Esclusioni: aggiungi e togli (attributo + tipo).
- [x] Test con lo `user` di NiceGUI.
