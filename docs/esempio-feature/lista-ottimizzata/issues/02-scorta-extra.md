# 02: Scorta extra come funzione pura in core

**Status:** done
**Blocked by:** 01
**Stima:** 2 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Scorta extra) · user story 9 · ADR 0026, SPEC §2.3
**Tocca:** `packages/core/src/spesometro_core/lista.py`; `packages/core/tests/test_lista.py`

**What to build:** dopo la scelta delle catene, la scorta extra sulle offerte con scarto ≤ −20% nelle catene della lista, con le regole per `tipo_durata`, la quantità di altre 2 settimane entro `limite_pezzi` e il budget per lista.

- [x] Candidati: offerta usabile in una catena della lista, riferimento nella stessa misura, scarto ≤ −sconto minimo.
- [x] `non_deperibile` sempre; `durata_stimata` con confidenza ≥ media e margine del 50%; `scadenza_reale` mai; senza tasso niente.
- [x] Quantità = tasso × 14, arrotondata, entro `limite_pezzi` meno la quantità in lista.
- [x] Budget: scarto crescente, salta chi sfora; somma alla riga esistente o riga nuova, segnata «scorta extra».
