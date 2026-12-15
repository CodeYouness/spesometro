# Grilling: lista ottimizzata con approvazione (5/12)

1. Catena abituale: dedotta dagli scontrini (più giorni di spesa negli ultimi 90 giorni) finché `User.catena_abituale` è vuota. — Youness, 5/12
2. Prezzo di un gruppo in una catena: offerta valida (rispettando condizioni) → ultimo prezzo pagato in quella catena → prezzo di riferimento personale, quest'ultimo solo per la catena abituale. Senza prezzo il gruppo resta nella catena abituale e non conta nel risparmio. — Youness, 5/12
3. Soglia di viaggio: provo ogni insieme di catene che contiene l'abituale (al massimo max_negozi); ogni gruppo va nella catena dell'insieme dove costa meno; una catena in più entra solo se la somma dei risparmi dei suoi gruppi ≥ risparmio_minimo_per_negozio. — Youness, 5/12
4. Prima dell'approvazione: togliere righe e cambiare quantità, il grafo ricalcola catene e totali; feedback «ne ho ancora / è finito prima» nel pezzo del magazzino completo. — Youness, 5/12
5. All'approvazione: lista salvata nell'app (ultima approvata, per catena) + pulsante che copia il testo. — Youness, 5/12
6. Pagina minima /preferenze: catena abituale, carte fedeltà, soglia di viaggio, max negozi, esclusioni. Primo taglio se si va lunghi. — Youness, 5/12
7. Scorta extra con le regole della SPEC §2.3 entra in questo pezzo (+~4 h). — Youness, 5/12
7b. Scorta extra: sconto ≥ 20% sul prezzo di riferimento personale, tetto 15 € per lista, quantità extra = fabbisogno di altre 2 settimane (entro limite_pezzi); valori modificabili in /preferenze (colonne nuove su user, migrazione). — Youness, 5/12
8. Budget 20 h. Ordine di taglio: pagina /preferenze (restano i default, il seed imposta la demo) → testo da copiare → scorta extra. Grafo, soglia di viaggio e approvazione non si tagliano. — Youness, 5/12
