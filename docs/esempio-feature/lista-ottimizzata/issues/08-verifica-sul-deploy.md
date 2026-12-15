# 08: Verifica sul deploy

**Status:** ready-for-human
**Blocked by:** 01–07
**Stima:** 0,5 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Testing Decisions) · user story 10–14

**What to build:** migrazione 0006 applicata alla produzione prima del merge (ok di Youness), deploy, poi una proposta, una modifica, un'approvazione, la copia e le preferenze sul deploy; righe del BACKLOG e di WORK_LOG.

- [ ] 0006 in produzione (Youness, `uv run alembic upgrade head` dal Mac col pooler 5432).
- [ ] Proposta → modifica → approva → copia sul deploy.
- [ ] `/preferenze` salva e la lista cambia.
