# Report eval: matching

Golden set del matching: versione 1, data 2026-12-05.
Righe annotate: 78 in 10 scontrini. Coppie «stesso gruppo sì/no»: 50.

Criteri (ADR 0021). **Misura a coppie**: due righe sono «lo stesso prodotto» nell'annotazione se hanno la stessa etichetta, nel rigioco se hanno lo stesso id; precision = coppie giuste su coppie del rigioco, recall = coppie giuste su coppie dell'annotazione; lo stesso per il gruppo. Etichette e id non si confrontano mai direttamente; le righe «non prodotto» non formano coppie. Una riga annotata senza voce nel rigioco conta come errore: non forma coppie e rende sbagliata ogni coppia «stesso gruppo sì/no» che la contiene.

**Prodotto giusto di una riga**: quello che il rigioco ha dato alle righe precedenti con la stessa etichetta di prodotto; se non ce ne sono, il prodotto è nuovo e nessun candidato è giusto. Curva e soglie usano le righe non risolte per regola né per alias.

## Metriche

| Metrica | `claude-haiku-5-5` (matching-v1) | `mistral-small-2603` (matching-v1) |
|---|---|---|
| Righe valutate | 78 su 78 | 78 su 78 |
| Precision prodotto | 73,7% | 53,3% |
| Recall prodotto | 100,0% | 57,1% |
| F1 prodotto | 84,8% | 55,2% |
| Precision gruppo | 85,4% | 100,0% |
| Recall gruppo | 87,2% | 72,3% |
| F1 gruppo | 86,3% | 84,0% |
| Accuracy sulle coppie «stesso gruppo» | 82,0% | 82,0% |
| Risolte da regola («non prodotto») | 9,0% | 9,0% |
| Risolte da alias | 5,1% | 5,1% |
| Risolte da trigrammi | 0,0% | 0,0% |
| Risolte dal modello (tra i candidati) | 3,8% | 5,1% |
| Risolte dal modello (prodotto nuovo) | 76,9% | 74,4% |
| Rimaste da abbinare | 5,1% | 6,4% |
| Risolte senza modello | 14,1% | 14,1% |
| Soglie usate (alta / bassa) | 0,85 / 0,40 | 0,85 / 0,40 |
| Soglia alta proposta | 0,60 | 0,60 |
| Soglia bassa proposta | 1,00 | 1,00 |
| Costo del rigioco (USD) | 0.0161148 | 0.00795675 |
| Tempo del rigioco (s) | 99,4 | 41,8 |

## Curva precision–soglia

Per ogni soglia: precision dell'abbinamento al primo candidato, sulle righe il cui primo candidato ha somiglianza almeno pari alla soglia (tra parentesi quante sono). Soglia alta proposta: la più bassa con precision ≥ 0,95.

| Soglia | `claude-haiku-5-5` (matching-v1) | `mistral-small-2603` (matching-v1) |
|---|---|---|
| 0,05 | 1,7% (58) | 1,7% (58) |
| 0,10 | 2,6% (38) | 2,4% (41) |
| 0,15 | 5,0% (20) | 4,3% (23) |
| 0,20 | 7,7% (13) | 6,2% (16) |
| 0,25 | 14,3% (7) | 14,3% (7) |
| 0,30 | 16,7% (6) | 16,7% (6) |
| 0,35 | 20,0% (5) | 20,0% (5) |
| 0,40 | 20,0% (5) | 20,0% (5) |
| 0,45 | 33,3% (3) | 33,3% (3) |
| 0,50 | 33,3% (3) | 33,3% (3) |
| 0,55 | 50,0% (2) | 50,0% (2) |
| 0,60 | 100,0% (1) | 100,0% (1) |
| 0,65 | 100,0% (1) | 100,0% (1) |
| 0,70 | 100,0% (1) | 100,0% (1) |
| 0,75 | 100,0% (1) | 100,0% (1) |
| 0,80 | 100,0% (1) | 100,0% (1) |
| 0,85 | n/d (0) | n/d (0) |
| 0,90 | n/d (0) | n/d (0) |
| 0,95 | n/d (0) | n/d (0) |
| 1,00 | n/d (0) | n/d (0) |

## Soglia bassa

Per ogni soglia: tra le righe il cui primo candidato ha somiglianza sotto la soglia, quota di quelle con il prodotto giusto tra i primi 10 candidati (le righe di prodotti nuovi non sono mancati). Soglia bassa proposta: la più alta con quota sotto il 5,0%.

| Soglia | `claude-haiku-5-5` (matching-v1) | `mistral-small-2603` (matching-v1) |
|---|---|---|
| 0,05 | 0,0% (0 su 9) | 0,0% (0 su 9) |
| 0,10 | 0,0% (0 su 29) | 0,0% (0 su 26) |
| 0,15 | 0,0% (0 su 47) | 0,0% (0 su 44) |
| 0,20 | 0,0% (0 su 54) | 0,0% (0 su 51) |
| 0,25 | 0,0% (0 su 60) | 0,0% (0 su 60) |
| 0,30 | 0,0% (0 su 61) | 0,0% (0 su 61) |
| 0,35 | 0,0% (0 su 62) | 0,0% (0 su 62) |
| 0,40 | 0,0% (0 su 62) | 0,0% (0 su 62) |
| 0,45 | 0,0% (0 su 64) | 0,0% (0 su 64) |
| 0,50 | 0,0% (0 su 64) | 0,0% (0 su 64) |
| 0,55 | 0,0% (0 su 65) | 0,0% (0 su 65) |
| 0,60 | 0,0% (0 su 66) | 0,0% (0 su 66) |
| 0,65 | 0,0% (0 su 66) | 0,0% (0 su 66) |
| 0,70 | 0,0% (0 su 66) | 0,0% (0 su 66) |
| 0,75 | 0,0% (0 su 66) | 0,0% (0 su 66) |
| 0,80 | 0,0% (0 su 66) | 0,0% (0 su 66) |
| 0,85 | 1,5% (1 su 67) | 1,5% (1 su 67) |
| 0,90 | 1,5% (1 su 67) | 1,5% (1 su 67) |
| 0,95 | 1,5% (1 su 67) | 1,5% (1 su 67) |
| 1,00 | 1,5% (1 su 67) | 1,5% (1 su 67) |

## Limiti del golden set e del metodo

- Golden set ridotto (ADR 0021): le 78 righe dei 10 scontrini del golden set dell'estrazione v1 e 50 coppie «stesso gruppo sì/no», al posto delle 200 righe della SPEC §5. Le percentuali hanno un'incertezza ampia.
- Etichette precompilate da un modello sul solo testo delle righe; le 34 voci incerte (21 righe e 13 coppie) sono state decise a mano da Youness il 2026-12-05. Un errore sistematico del modello sulle altre righe può essere sfuggito e favorire una pipeline che ragiona allo stesso modo.
- Annotato durante l'implementazione del matching, non prima (deroga dichiarata in ADR 0021): chi annotava conosceva già le regole della pipeline.
- Catene: 8 scontrini Lidl e 2 della catena `altra` (Conad e Iperlando). Lo stesso bisogno in due catene compare in due sole coppie, entrambe «sì» per gruppo e non per prodotto (pizza bianca Conad e pinsa Lidl, fusi Iperlando e ali Lidl): nessun prodotto è misurato in due catene.
- Il gruppo è un giudizio sul bisogno di chi ha fatto la spesa: per esempio tutto il cibo per il gatto (umido, paté, snack) è un solo gruppo, come fusi e ali di pollo, pagnotta e baguette, latte fresco e UHT.
- Coppie sbilanciate dopo la verifica: 29 «sì» e 21 «no», contro la metà e metà prevista (ADR 0021).
- Deroga a «revisione umana sotto soglia» (ADR 0021): sotto la soglia bassa il modello crea prodotti e gruppi `auto`, rivisti dopo; il rigioco misura proprio quei prodotti.
- Deroga a «golden set annotato prima» (SPEC §5, ADR 0021): il golden set del matching è ridotto, precompilato da un modello, verificato a mano e annotato durante l'implementazione, con soglie provvisorie.
- Conad e Iper Lando sono entrambe catena `altra`: dizionari e alias «per catena» le mescolano, quindi un alias nato in una vale anche nell'altra.
- Le soglie proposte vengono da poche righe: sono un punto di partenza da rivedere quando il golden set cresce.

## Soglie scelte (ticket 21)

**Restano 0,85 (alta) e 0,40 (bassa)**, confermato da Youness il 2026-12-05. Le regole del ticket darebbero 0,60 e 1,00, e non si adottano:

- **Alta 0,60**: sopra 0,55 la curva contiene una sola riga (`2026-11-15_lidl` riga 1, primo candidato a 0,833, giusto). Una precision su una sola riga non basta per abbassare la soglia, e un abbinamento automatico sbagliato costa più di una chiamata al modello (circa 0,0001 $ per riga).
- **Bassa 1,00**: quasi tutte le righe del golden set sono prodotti nuovi. Il prodotto giusto è quindi tra i primi 10 candidati in meno del 5% delle righe a ogni soglia, e la regola «la più alta sotto il 5%» prende il massimo. Una bassa sopra l'alta cancella le tre zone della SPEC §3.3 punto 4.
- **Le soglie, su questo golden set, quasi non spostano le metriche.** Una prova a 0,60/0,40 (due rigiochi, 0,023 $) ha cambiato una sola riga: quella a 0,833 è passata per trigrammi invece che dal modello, con lo stesso prodotto. Tutte le altre differenze vengono dal modello, che a ogni giro lascia da abbinare righe diverse: l'F1 prodotto di Haiku è passato da 84,8% a 59,3%, quello di Mistral da 55,2% a 50,0%. Su 78 righe il rumore tra due giri supera qualunque effetto delle soglie.
- **Da rifare** quando il golden set avrà più righe di prodotti già visti (varianti dello stesso testo, stesso prodotto in catene diverse): solo così la curva avrà punti sopra 0,55.

**Modelli.** In questo giro Haiku 5.5 ha l'F1 prodotto più alto (84,8% contro 55,2%) e un F1 gruppo simile (86,3% contro 84,0%), con costo e tempo doppi (0,016 $ contro 0,008 $). Il rumore tra un giro e l'altro non permette di dire che sia migliore. Il default `TEXT_PROVIDER=mistral` resta (ADR 0021): la differenza è segnalata qui, non adottata.

**Embedding** (ADR 0010): questo eval non li giustifica. I trigrammi risolvono 0–1 righe e gli errori vengono dal modello sui prodotti nuovi, non da candidati mancanti.
