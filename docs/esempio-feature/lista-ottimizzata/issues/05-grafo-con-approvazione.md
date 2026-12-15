# 05: Grafo LangGraph con approvazione e checkpoint su Postgres

**Status:** done
**Blocked by:** 01, 02, 03, 04
**Stima:** 3 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Grafo) · user story 10–13, 16 · SPEC §3.5
**Tocca:** `apps/web/src/spesometro_web/lista/grafo.py` (nuovo); `apps/web/src/spesometro_web/pagine.py` (lifespan del pool); test di integrazione

**What to build:** il grafo `stima_fabbisogno → genera_lista → confronta_offerte → ottimizza_carrello → approvazione (interrupt) → esporta`, con ripresa `modifica` / `approva` / `scarta`, `AsyncPostgresSaver` sul pool psycopg (pooler 5432, `prepare_threshold=None`), `thread_id` = riga `shopping_list` in proposta; una nuova proposta scarta quella aperta.

- [x] Nodi con sole letture prima dell'interrupt; `esporta` unico a scrivere.
- [x] Modifica: righe tolte e quantità cambiate ricalcolano catene e totali.
- [x] Approva salva righe, totale, risparmio, spiegazione e testo; scarta chiude senza salvare righe.
- [x] Ripresa da un nuovo grafo con lo stesso `thread_id` (checkpoint persistito).
