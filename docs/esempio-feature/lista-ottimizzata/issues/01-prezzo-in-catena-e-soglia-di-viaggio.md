# 01: Prezzo in catena e soglia di viaggio come funzioni pure in core

**Status:** done
**Blocked by:** None (can start immediately)
**Stima:** 3 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Catena abituale; Prezzo in catena; Soglia di viaggio) · user story 1–8 · ADR 0026
**Tocca:** `packages/core/src/spesometro_core/lista.py` (nuovo); test `packages/core/tests/test_lista.py` (nuovo)

**What to build:** le regole della lista ottimizzata senza query né orologio: catena abituale dedotta dai giorni di spesa, misura del gruppo, prezzo in catena con la sua fonte, offerta usabile (carta, multi-acquisto, anomalia, esclusioni), costo di una riga, scelta dell'insieme di catene con la soglia di viaggio, spiegazione.

- [x] Catena abituale: preferenza, poi più giorni negli ultimi 90, parità sulla più recente, fallback ultimo scontrino.
- [x] Prezzo in catena nell'ordine offerta → ultimo pagato → riferimento (solo abituale); misure diverse scartate.
- [x] Offerta usabile: `serve_carta`, `multi_acquisto` (quantità minima, mai sui gruppi al pezzo), anomala, esclusioni allergia fail-closed e dieta.
- [x] Soglia di viaggio: insiemi con l'abituale fino a `max_negozi`, risparmio per catena aggiunta ≥ soglia, costo minimo, parità sul minor numero di catene; gruppo senza prezzo nell'abituale non conta nel risparmio.
- [x] Spiegazione deterministica (catena abituale e perché, risparmio di ogni catena aggiunta, migliore scartata sotto soglia).
