# 04: Migrazione 0006: preferenze della scorta, `shopping_list`, tabelle del checkpointer

**Status:** done
**Blocked by:** None (can start immediately)
**Stima:** 1,5 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Persistenza: migrazione 0006; Dipendenze) · user story 11, 13, 14
**Tocca:** `packages/db/migrations/versions/0006_lista_approvata.py` (nuovo); `packages/db/src/spesometro_db/models.py`; `apps/web/pyproject.toml`, `uv.lock`; `test_migrazione.py`

**What to build:** le colonne `scorta_sconto_minimo` e `scorta_budget` su `app_user`, la tabella `shopping_list` col modello ORM, le tabelle del checkpointer LangGraph create dalle istruzioni della versione pinnata (non da `setup()` a runtime), RLS senza policy su tutte; dipendenze `langgraph`, `langgraph-checkpoint-postgres`, `psycopg`, `psycopg-pool` pinnate.

- [x] Colonne con default e check.
- [x] `shopping_list` con stato, righe JSONB, totali, spiegazione, testo, indice.
- [x] Tabelle del checkpointer e `checkpoint_migrations` allineate alla versione pinnata.
- [x] `upgrade`/`downgrade` testati; `alembic check` pulito.
