# 03: Letture dal database per la lista ottimizzata

**Status:** done
**Blocked by:** 01
**Stima:** 3 h
**Spec:** `.scratch/lista-ottimizzata/spec.md` (Catena abituale; Prezzo in catena; Esclusioni) · user story 1, 2, 5, 6, 15
**Tocca:** `packages/db/src/spesometro_db/lista.py` (nuovo); test di integrazione in `packages/db/tests/`

**What to build:** una lettura che porta a `lista.py` di core tutto quello che serve, in poche query e filtrata per `user_id`: giorni di spesa per catena negli ultimi 90 giorni, preferenze (catena abituale, carte, soglia, max negozi, scorta), esclusioni, ultimo prezzo pagato per gruppo, catena e misura, osservazioni per il prezzo di riferimento, offerte valide abbinate con attributi (del prodotto o del gruppo) e `limite_pezzi`.

- [x] Giorni di spesa per catena e ultimo scontrino.
- [x] Ultimo prezzo pagato per gruppo, catena e misura (`price_observation`, fonte scontrino, senza promo).
- [x] Offerte valide con attributi e verifica (prodotto dell'offerta, altrimenti unione dei prodotti del gruppo).
- [x] Test di integrazione con due utenti.
