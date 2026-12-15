# 06: Pagina `/lista`: proposta, modifica, approvazione, lista approvata e copia

**Status:** done
**Blocked by:** 05
**Stima:** 3 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Pagine) · user story 2, 3, 8–12
**Tocca:** `apps/web/src/spesometro_web/magazzino/pagina_lista.py`, `testi.py` (o modulo `lista/`); test NiceGUI

**What to build:** `/lista` con l'ultima lista approvata e «Copia», «Prepara la lista», la proposta per catena con prezzi, fonti, costi, badge, totali, risparmio e spiegazione, «Togli» e quantità per riga, «Ricalcola», «Approva», «Scarta».

- [x] Lista approvata e «Copia» con `ui.clipboard.write`.
- [x] Proposta con badge (scorta extra, prezzo sconosciuto, stima provvisoria, non rivisto, da verificare).
- [x] Azioni che riprendono il grafo; messaggio se il database è giù.
- [x] Test con lo `user` di NiceGUI e selettori `mark`.
