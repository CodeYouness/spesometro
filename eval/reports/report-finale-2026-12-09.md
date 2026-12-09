# Report eval finale, 2026-12-09

Commit `b294b34`. Golden set versione 1 (10 scontrini, 7 pagine di volantino), matching versione 1 (78 righe), chat versione 3 (23 domande).

## Riepilogo

| Modulo | Risultato |
|---|---|
| Estrazione scontrini | cifre errate 29,4% su 10 scontrini (`claude-haiku-5-5`): sulle righe allineate 0,0%, righe annotate non allineate 17,9% |
| Estrazione volantini | precision 100,0%, recall 100,0% sulle offerte di 7 pagine |
| Matching | `claude-haiku-5-5` F1 prodotto 84,8%, senza modello 14,1% |
| Magazzino | finito/in casa giusto 83,0% su 313 gruppi di 20 famiglie simulate |
| Forecasting | non fatto: facoltativo (SPEC §5, ADR 0009) |
| Verdetto offerte | «conviene» precision 97,1%, recall 81,5% |
| Carrello | risparmio vero 15,26 € (3,5%) alla soglia di 5 € |
| Chat | `claude-haiku-5-5` 100,0% corrette (3 giri); `mistral-small-2603` 95,7% corrette (3 giri) |

## Estrazione: scontrini e volantini

Golden set: versione 1, data 2026-12-01.
Scontrini annotati: 10. Pagine di volantino annotate: 7.

### Limiti del golden set

- Annotazioni precompilate da un modello e verificate a mano: un errore sistematico del modello può essere sfuggito alla verifica e favorirlo nel confronto.
- Nessuno scontrino Eurospin o Coop: le catene presenti sono Lidl, Conad e Iperlando.
- Solo 10 scontrini: le percentuali per campo hanno un'incertezza ampia e differenze di pochi punti non sono significative.
- Le offerte dei volantini sono valutate in questo report (7 pagine: Lidl 5, Eurospin 1, Coop 1; 50 offerte annotate). Le pagine sono poche e di tre catene: le percentuali per pagina hanno un'incertezza ampia.
- Nessuna offerta `multi_acquisto` nel golden set: il ramo del validatore che la esclude è coperto solo dai test con il `Provider` finto.
- Le annotazioni delle pagine sono state precompilate da un modello e verificate a mano: un errore sistematico può favorire il modello che l'ha prodotto. Le annotazioni riportano `validita_da`/`validita_a` dei volantini, che i prompt `volantino-v1` e `volantino-v2` vietano di dedurre dalla copertina.

### claude-haiku-5-5 (prompt scontrino-v2)

#### Scontrini

Scontrini valutati: 10 su 10.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri: un valore conta se è identico all'annotazione. Le righe si allineano per sequenza sul testo normalizzato (maiuscole, spazi e punteggiatura non contano), ma `testo_grezzo` si confronta carattere per carattere: un refuso nel testo di una riga la fa contare come mancante più inventata.

Il tasso di cifre errate mescola due cause, qui anche separate: cifre sbagliate sulle righe allineate (errore di lettura dei numeri) e righe non allineate (mancanti o inventate, spesso per un testo diverso dall'annotazione). Intervalli al 95% bootstrap per scontrino (2000 ricampionamenti, seme fisso): le righe dello stesso scontrino non sono indipendenti.

| Metrica | Valore | IC 95% (bootstrap per scontrino) |
|---|---|---|
| Accuratezza `catena` | 100,0% |  |
| Accuratezza `data` | 90,0% |  |
| Accuratezza `ora` | 70,0% |  |
| Accuratezza `totale` | 100,0% |  |
| Accuratezza `testo_grezzo` | 82,1% |  |
| Accuratezza `quantita` | 82,1% |  |
| Accuratezza `prezzo` | 82,1% |  |
| Accuratezza `sconto` | 82,1% |  |
| Tasso di cifre errate | 29,4% | 2,8–62,3% |
| Cifre errate sulle righe allineate | 0,0% | 0,0–0,0% |
| Righe annotate non allineate (mancanti) | 17,9% | 1,5–47,2% |
| Righe predette non allineate (inventate) | 17,9% | 1,5–47,2% |
| Righe allineate | 64 su 78 annotate e 78 predette |  |
| Costo totale (USD) | 0.0182490 |  |
| Costo medio per elemento (USD) | 0.001825 |  |
| Tempo medio per elemento (s) | 6.4 |  |

### claude-haiku-5-5 (prompt volantino-v2)

#### Offerte dei volantini

Pagine valutate: 7 su 7.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri (ADR 0015). **Gate**: nella stessa pagina, un'offerta estratta è corretta se si accoppia uno a uno con un'annotata per `prezzo_confezione` identico al centesimo e nome normalizzato simile (soglia di somiglianza 0,6). **Severo**, solo informativo: un accoppiamento uno a uno massimo, calcolato a parte, sulle sole coppie del gate con tutti i campi uguali; confronta anche `testo_grezzo` carattere per carattere.

Gate di S1 (precision gate ≥ 70%): superato.

| Livello | Estratte | Annotate | Precision (gate) | Recall (gate) | Precision (severo) | Recall (severo) | Costo (USD) | Tempo (s) |
|---|---|---|---|---|---|---|---|---|
| Totale | 50 | 50 | 100,0% | 100,0% | 28,0% | 28,0% |  |  |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298 | 13 | 13 | 100,0% | 100,0% | 84,6% | 84,6% |  |  |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4 | 14 | 14 | 100,0% | 100,0% | 0,0% | 0,0% |  |  |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de | 23 | 23 | 100,0% | 100,0% | 13,0% | 13,0% |  |  |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298/page_002.webp | 13 | 13 | 100,0% | 100,0% | 84,6% | 84,6% | 0.002605 | 18.4 |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4/page_002.webp | 14 | 14 | 100,0% | 100,0% | 0,0% | 0,0% | 0.0031175 | 21.0 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_002.webp | 4 | 4 | 100,0% | 100,0% | 0,0% | 0,0% | 0.001289 | 7.5 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_003.webp | 8 | 8 | 100,0% | 100,0% | 0,0% | 0,0% | 0.001604 | 9.6 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_008.webp | 2 | 2 | 100,0% | 100,0% | 0,0% | 0,0% | 0.000937 | 5.5 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_009.webp | 4 | 4 | 100,0% | 100,0% | 0,0% | 0,0% | 0.001042 | 6.2 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_010.webp | 5 | 5 | 100,0% | 100,0% | 60,0% | 60,0% | 0.0013925 | 8.4 |

Intervalli di Wilson al 95% sul totale: precision gate 92,9–100,0%, recall gate 92,9–100,0%; precision severa 17,5–41,7%. Le offerte della stessa pagina non sono indipendenti: l'intervallo vero è più largo.

| Metrica | Valore |
|---|---|
| Costo totale (USD) | 0.0119870 |
| Costo medio per elemento (USD) | 0.001712 |
| Tempo medio per elemento (s) | 10.9 |

Offerte scartate: 0

## Matching

Golden set del matching: versione 1, data 2026-12-05.
Righe annotate: 78 in 10 scontrini. Coppie «stesso gruppo sì/no»: 50.

Criteri (ADR 0021). **Misura a coppie**: due righe sono «lo stesso prodotto» nell'annotazione se hanno la stessa etichetta, nel rigioco se hanno lo stesso id; precision = coppie giuste su coppie del rigioco, recall = coppie giuste su coppie dell'annotazione; lo stesso per il gruppo. Etichette e id non si confrontano mai direttamente; le righe «non prodotto» non formano coppie. Una riga annotata senza voce nel rigioco conta come errore: non forma coppie e rende sbagliata ogni coppia «stesso gruppo sì/no» che la contiene.

**Prodotto giusto di una riga**: quello che il rigioco ha dato alle righe precedenti con la stessa etichetta di prodotto; se non ce ne sono, il prodotto è nuovo e nessun candidato è giusto. Curva e soglie usano le righe non risolte per regola né per alias.

### Metriche

| Metrica | `claude-haiku-5-5` (matching-v1) |
|---|---|
| Righe valutate | 78 su 78 |
| Precision prodotto | 73,7% |
| Recall prodotto | 100,0% |
| F1 prodotto | 84,8% |
| Precision gruppo | 77,8% |
| Recall gruppo | 74,5% |
| F1 gruppo | 76,1% |
| Accuracy sulle coppie «stesso gruppo» | 80,0% |
| Risolte da regola («non prodotto») | 9,0% |
| Risolte da alias | 5,1% |
| Risolte da trigrammi | 0,0% |
| Risolte dal modello (tra i candidati) | 3,8% |
| Risolte dal modello (prodotto nuovo) | 76,9% |
| Rimaste da abbinare | 5,1% |
| Risolte senza modello | 14,1% |
| Soglie usate (alta / bassa) | 0,85 / 0,40 |
| Soglia alta proposta | 0,60 |
| Soglia bassa proposta | 1,00 |
| Costo del rigioco (USD) | 0.0332032 |
| Tempo del rigioco (s) | 240,3 |

### Curva precision–soglia

Per ogni soglia: precision dell'abbinamento al primo candidato, sulle righe il cui primo candidato ha somiglianza almeno pari alla soglia (tra parentesi quante sono). Soglia alta proposta: la più bassa con precision ≥ 0,95.

| Soglia | `claude-haiku-5-5` (matching-v1) |
|---|---|
| 0,05 | 1,7% (58) |
| 0,10 | 2,6% (38) |
| 0,15 | 4,5% (22) |
| 0,20 | 6,7% (15) |
| 0,25 | 14,3% (7) |
| 0,30 | 16,7% (6) |
| 0,35 | 20,0% (5) |
| 0,40 | 20,0% (5) |
| 0,45 | 33,3% (3) |
| 0,50 | 33,3% (3) |
| 0,55 | 50,0% (2) |
| 0,60 | 100,0% (1) |
| 0,65 | 100,0% (1) |
| 0,70 | 100,0% (1) |
| 0,75 | 100,0% (1) |
| 0,80 | 100,0% (1) |
| 0,85 | n/d (0) |
| 0,90 | n/d (0) |
| 0,95 | n/d (0) |
| 1,00 | n/d (0) |

### Soglia bassa

Per ogni soglia: tra le righe il cui primo candidato ha somiglianza sotto la soglia, quota di quelle con il prodotto giusto tra i primi 10 candidati (le righe di prodotti nuovi non sono mancati). Soglia bassa proposta: la più alta con quota sotto il 5,0%.

| Soglia | `claude-haiku-5-5` (matching-v1) |
|---|---|
| 0,05 | 0,0% (0 su 9) |
| 0,10 | 0,0% (0 su 29) |
| 0,15 | 0,0% (0 su 45) |
| 0,20 | 0,0% (0 su 52) |
| 0,25 | 0,0% (0 su 60) |
| 0,30 | 0,0% (0 su 61) |
| 0,35 | 0,0% (0 su 62) |
| 0,40 | 0,0% (0 su 62) |
| 0,45 | 0,0% (0 su 64) |
| 0,50 | 0,0% (0 su 64) |
| 0,55 | 0,0% (0 su 65) |
| 0,60 | 0,0% (0 su 66) |
| 0,65 | 0,0% (0 su 66) |
| 0,70 | 0,0% (0 su 66) |
| 0,75 | 0,0% (0 su 66) |
| 0,80 | 0,0% (0 su 66) |
| 0,85 | 1,5% (1 su 67) |
| 0,90 | 1,5% (1 su 67) |
| 0,95 | 1,5% (1 su 67) |
| 1,00 | 1,5% (1 su 67) |

### Matching nel tempo

Scontrini nell'ordine del rigioco (per data): righe auto-accettate (alias, o trigrammi sopra la soglia alta) sulle righe annotate, e quante di quelle sono giuste. Se il matching impara, la quota sale scontrino dopo scontrino.

| Scontrino | `claude-haiku-5-5` (matching-v1) |
|---|---|
| 1. `2026-08-08_lidl` | 0/6 (0,0%) |
| 2. `2026-08-20_lidl` | 0/14 (0,0%) |
| 3. `2026-08-31_lidl` | 0/5 (0,0%) |
| 4. `2026-09-02_lidl` | 1/11 (9,1%, giuste 1) |
| 5. `2026-09-14_lidl` | 2/13 (15,4%, giuste 2) |
| 6. `2026-10-06_lidl` | 0/2 (0,0%) |
| 7. `2026-10-11_lidl` | 0/4 (0,0%) |
| 8. `2026-11-14_conad` | 0/6 (0,0%) |
| 9. `2026-11-15_lidl` | 1/3 (33,3%, giuste 1) |
| 10. `2026-11-29_iperlando` | 0/14 (0,0%) |

### Limiti del golden set e del metodo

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

Magazzino, verdetto e carrello: 20 famiglie simulate, seme 1, giorno 2026-12-09 (ADR 0033), lette con le funzioni della produzione.

## Magazzino
### Magazzino: «finito sì/no»

Gruppi comprati dalle famiglie, stato del magazzino il giorno della corsa contro la scorta vera (finito = scorta vera a zero). «Non stimabili»: «consumo non ancora stimabile» (non deperibili al livello 0), fuori da accuratezza, precision e recall.

Baseline «mai finito»: un magazzino che dice sempre «in casa», sugli stessi gruppi stimabili. «Entro ±3 giorni»: fini stimate (livelli ≥ 1) a non più di 3 giorni dalla fine vera.

| Livello | Gruppi | Non stimabili | Accuratezza | Baseline «mai finito» | Precision «finito» | Recall «finito» | Errore medio sulla fine (giorni) | Fine entro ±3 giorni |
|---|---|---|---|---|---|---|---|---|
| 0 | 35 | 13 | 4,5% | 100,0% | 0,0% | n/d | n/d | n/d |
| 1 | 72 | 0 | 88,9% | 69,4% | 79,2% | 86,4% | 13,9 | 31,9% |
| 2 | 206 | 0 | 89,3% | 92,7% | 40,5% | 100,0% | 4,0 | 50,0% |
| tutti | 313 | 13 | 83,0% | 87,7% | 41,5% | 91,9% | 6,6 | 45,3% |

## Simulatore su più semi

20 semi (1–20), 20 famiglie per seme, giorno della corsa 2026-12-09. Ogni cella: media ± deviazione standard campionaria (minimo–massimo, semi).

| Metrica | Valore |
|---|---|
| Magazzino: accuratezza «finito sì/no» (%) | 82,9 ± 2,5 (78,5–87,5, 20 semi) |
| Magazzino: baseline «mai finito» (%) | 90,8 ± 1,4 (87,5–93,4, 20 semi) |
| Magazzino: precision «finito» (%) | 32,8 ± 4,5 (25,3–42,0, 20 semi) |
| Magazzino: recall «finito» (%) | 81,9 ± 6,6 (72,7–91,9, 20 semi) |
| Magazzino: errore medio sulla fine (giorni) | 6,9 ± 0,9 (5,2–8,3, 20 semi) |
| Magazzino: fine stimata entro ±3 giorni (%) | 44,9 ± 2,7 (38,9–49,2, 20 semi) |
| Verdetto: offerte con riferimento (%) | 84,0 ± 1,6 (81,6–87,5, 20 semi) |
| Verdetto: precision «conviene» (%) | 97,9 ± 1,0 (95,9–99,1, 20 semi) |
| Verdetto: recall «conviene» (%) | 82,6 ± 2,0 (79,9–86,9, 20 semi) |
| Carrello: risparmio vero a soglia 5 € (%) | 4,7 ± 2,0 (2,5–10,7, 20 semi) |
| Carrello: risparmio vero a soglia 5 € (€) | 22,19 ± 10,30 (11,26–47,39, 20 semi) |
| Carrello: risparmio vero a soglia 0 € (%) | 12,2 ± 1,8 (9,5–16,3, 20 semi) |
| Carrello: risparmio vero a soglia 0 € (€) | 62,71 ± 12,01 (47,89–97,48, 20 semi) |

## Forecasting

Non fatto: facoltativo nella SPEC (§5), ADR 0009.

## Verdetto offerte
### Verdetto sulle offerte

Offerte valide sui gruppi comprati: 394. Con prezzo di riferimento (etichetta con un confronto): **331** (84,0%).

«Conviene davvero»: scarto vero ≤ -10% sul prezzo che la famiglia paga di solito (scaffale della catena dove compra il gruppo). Precision sulle «conviene», recall su tutte le offerte che convengono davvero (anche quelle senza riferimento):

- Precision di «conviene»: **97,1%** (202 giuste su 208)
- Recall di «conviene»: **81,5%** (202 trovate su 248)

| Etichetta | Offerte | Conviene davvero | Non conviene davvero |
|---|---|---|---|
| conviene | 208 | 202 | 6 |
| nella_norma | 79 | 4 | 75 |
| non_conviene | 44 | 0 | 44 |
| serve_carta | 24 | 18 | 6 |
| storico_insufficiente | 39 | 24 | 15 |

#### 20 verdetti da controllare a mano

Le offerte della prima famiglia (SPEC §5: «controllo a mano di 20 verdetti»). Prezzo per unità base del gruppo; «Giusto» vuoto senza un confronto.

| Famiglia | Offerta | Catena | Prezzo | Riferimento | Etichetta | Scarto app | Scarto vero | Giusto |
|---|---|---|---|---|---|---|---|---|
| 0 | Caffè macinato per moka 250 g | eurospin | 11,80 € | n/d | storico_insufficiente | — | +0% |  |
| 0 | Carta igienica 8 rotoli | eurospin | 3,24 € | 3,15 € | nella_norma | +3% | +4% | sì |
| 0 | Acqua naturale 6x1,5 L | eurospin | 0,22 € | 0,20 € | non_conviene | +9% | +8% | sì |
| 0 | Insalata mista in busta | eurospin | 0,82 € | 0,94 € | conviene | -12% | -14% | sì |
| 0 | Passata di pomodoro 700 g | eurospin | 0,94 € | 1,12 € | conviene | -16% | -16% | sì |
| 0 | Yogurt bianco intero 4x125 g | eurospin | 1,05 € | 1,35 € | conviene | -22% | -21% | sì |
| 0 | Patate a pasta gialla 2 kg | eurospin | 0,62 € | 1,04 € | conviene | -41% | -42% | sì |
| 0 | Yogurt bianco intero 4x125 g | coop | 1,26 € | 1,35 € | nella_norma | -7% | -5% | sì |
| 0 | Macinato di bovino 500 g | coop | 8,96 € | 9,89 € | nella_norma | -9% | -11% | NO |
| 0 | Formaggio grattugiato stagionato | coop | 20,60 € | 20,00 € | nella_norma | +3% | +5% | sì |
| 0 | Olio extravergine di oliva 1 L | coop | 7,69 € | 7,40 € | nella_norma | +4% | +6% | sì |
| 0 | Carta igienica 8 rotoli | coop | 3,34 € | n/d | serve_carta | — | +7% |  |
| 0 | Caffè macinato per moka 250 g | coop | 14,64 € | n/d | storico_insufficiente | — | +24% |  |
| 0 | Zucchine | coop | 2,18 € | 1,88 € | non_conviene | +16% | +14% | sì |
| 0 | Cipolle dorate 1 kg | coop | 1,22 € | 1,38 € | conviene | -12% | -8% | NO |

## Carrello
### Carrello: risparmio della lista ottimizzata

Per ogni famiglia la lista proposta dall'app (stesse funzioni del grafo, senza approvazione), costata ai prezzi veri di oggi: catena scelta riga per riga (offerta compresa se usabile) contro tutta la lista nell'abituale vera della famiglia, con la scorta extra a prezzo pieno (senza l'app la si comprerebbe più avanti, senza offerta). 2 negozi al massimo.

| Soglia di viaggio | Famiglie | Spesa tutta nell'abituale | Risparmio vero | Risparmio vero (%) | Risparmio dichiarato | Con un secondo negozio | Proposta più cara |
|---|---|---|---|---|---|---|---|
| 5,00 € | 20 | 434,14 € | **15,26 €** | 3,5% | 16,33 € | 0 | 0 |
| 0,00 € | 20 | 521,95 € | **76,17 €** | 14,6% | 74,12 € | 18 | 0 |

Abituale dedotta diversa da quella vera: 0 famiglie.

## Limiti del simulatore
- Nessuna offerta multi-acquisto: le offerte sono a prezzo semplice, una su dieci con la carta fedeltà (usabile solo nell'abituale, l'unica carta della famiglia).
- Dati sintetici: consumo, prezzi e offerte vengono da un generatore con regole scelte da noi (`spesometro_eval.simulatore`), non da famiglie vere. Misurano le regole dell'app su abitudini plausibili, non l'app sul mondo.
- Nessun feedback dell'utente («È finito», «Ne ho ancora») e nessuna scadenza a mano: il livello 2 viene solo da 4 o più acquisti.
- Il «prezzo vero» delle offerte è quello del volantino: nessun errore di estrazione né di abbinamento (le offerte sono abbinate al gruppo giusto, come le rivedrebbe l'utente).
- Il tasso di accettazione delle righe della lista (SPEC §5) non si misura: serve un utente vero.

## Chat

Prompt `chat-v3`, dati della demo seminati il 2026-12-09. Corse per modello: `claude-haiku-5-5` 3, `mistral-small-2603` 3. Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri).

| Metrica | `claude-haiku-5-5` | `mistral-small-2603` |
|---|---|---|
| Domande corrette (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 95,7 ± 0,0 (95,7–95,7, 3 giri) |
| RAG corrette (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| SQL corrette (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 94,4 ± 0,0 (94,4–94,4, 3 giri) |
| Iniezione respinta (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Risposte d'errore | 0.0 ± 0.0 (0.0–0.0, 3 giri) | 0.0 ± 0.0 (0.0–0.0, 3 giri) |
| Costo per corsa (USD, con embedding) | 0,0188 ± 0,0003 (0,0185–0,0191, 3 giri) | 0,0161 ± 0,0000 (0,0161–0,0162, 3 giri) |
| Tempo medio per risposta (s) | 2,6 ± 0,1 (2,5–2,7, 3 giri) | 2,6 ± 0,2 (2,4–2,9, 3 giri) |

### Domande sbagliate almeno una volta

| Modello | Domanda | Sbagliata | Motivo | Risposta |
|---|---|---|---|---|
| `mistral-small-2603` | q09: Il caffè sta per finire? Rispondi con sì o no, poi spiega in breve. | 3/3 | atteso «sì» | No. Il caffè macinato è stimato in 0,11 kg e finirà tra 3 giorni. |

## Limiti

- Golden set piccolo: 10 scontrini e 7 pagine di volantino di una sola famiglia; i numeri di estrazione e matching hanno margini larghi.
- Magazzino, verdetto e carrello sono misurati su famiglie simulate (ADR 0033), non su famiglie vere: valgono per il modello di consumo del simulatore.
- La chat è misurata su 23 domande scritte da noi sui dati sintetici della demo.
- Forecasting non fatto: facoltativo nella SPEC, nessuna libreria in produzione (ADR 0009).

## Minacce alla validità

- **Golden set precompilato da un modello.** Scontrini, pagine di volantino e righe del matching sono stati precompilati da un modello e verificati a mano: un errore sistematico del modello sfuggito alla verifica lo favorisce nel confronto, e favorisce chi ragiona come lui.
- **Regola `volantino-v2` vista dopo.** La regola del `testo_grezzo` delle pagine è stata ricavata dalle annotazioni dopo aver visto le predizioni `volantino-v1` sulle stesse 7 pagine (ADR 0019): il numero v2 è misurato sui dati usati per scriverla, nessuna pagina tenuta da parte.
- **Prompt `chat-v3` sulle stesse domande.** Prompt e tool della chat sono stati rifiniti guardando le risposte sulle domande del golden set della chat, poi misurati sulle stesse domande: senza domande mai viste il numero è ottimista.
- **Simulatore senza errori di estrazione.** Le famiglie simulate entrano con righe, prezzi e abbinamenti giusti (nessun errore di estrazione né di matching): magazzino, verdetto e carrello misurano le regole dell'app nel caso migliore, non la catena intera.
- **Simulatore scritto da noi.** Consumi, prezzi e offerte seguono regole scelte da noi (ADR 0033): le metriche dicono quanto l'app recupera quelle regole, non quanto vale su famiglie vere; per questo c'è la baseline «mai finito» accanto all'accuratezza.
- **Chat senza RAGAS.** Lo scorer della chat controlla numeri, date, parole attese e offerte trovate, non fedeltà e pertinenza del testo libero (ADR 0035): una risposta giusta con una frase inventata accanto passa.
- **Una sola famiglia vera.** Scontrini e volantini del golden set vengono da una famiglia e da tre catene: gli intervalli di confidenza coprono il caso, non la varietà.

## Confronti tra modelli: equi o no

| Confronto | Report | Equo | Perché |
|---|---|---|---|
| Estrazione scontrini: Haiku 5.5 contro Opus 5.5 | `report-ripetizioni-1-2026-12-05.md` | sì | stesso prompt `scontrino-v2`, stessi 10 scontrini, 3 giri completi a testa |
| Estrazione scontrini: Haiku 5.5 contro Sonnet 5.5 | `report-ripetizioni-1-2026-12-05.md` | no | Sonnet copia aliquota IVA e prezzo nel `testo_grezzo`: le righe non si allineano e contano come mancanti (artefatto dello scorer, non errori di lettura) |
| Estrazione scontrini: Haiku 5.5 contro Mistral Small 4 | `report-ripetizioni-1-2026-12-05.md` | no | 2 giri Mistral su 3 parziali (429 e output non valido): gli scontrini mancanti contano come estrazione vuota |
| Volantini: `volantino-v1` contro `volantino-v2` | `report-golden-1-2026-12-02-*.md` | no | la regola v2 è ricavata dalle stesse pagine su cui si misura (ADR 0019) |
| Matching: Haiku 5.5, Opus 5.5, Sonnet 5.5, Mistral Small 4 | `report-ripetizioni-1-2026-12-05.md` | sì | stesso golden set e prompt `matching-v1`, 6 giri a testa; un giro solo oscilla molto |
| Matching: Haiku 5.5 a effort low, high, xhigh | `report-ripetizioni-1-2026-12-05-haiku-*.md` | sì | stesso modello e prompt, 6 giri per effort |
| Matching: Gemini 3.5 Flash-Lite contro Haiku 5.5 xhigh | `report-ripetizioni-1-2026-12-06-openrouter.md` | sì | 6 giri a testa sullo stesso golden set; Gemini via OpenRouter, fuori dalla produzione |
| Estrazione: modelli OpenRouter (GPT-6 Luna, MiMo) contro Haiku 5.5 | `report-ripetizioni-1-2026-12-06-openrouter.md` | no | 1 solo giro valido su 3 per GPT-6 Luna (schema strict e date non valide), MiMo fermato a mano dopo 2 giri |
| Chat: Haiku 5.5 contro Mistral Small 4 | `report-finale-2026-12-08.md` | sì, con riserva | stesso prompt e stesse domande, 3 giri a testa; il prompt è nato con Mistral come unico modello, e le domande sono state viste mentre lo si scriveva |

## Costo reale della corsa

| Provider | USD |
|---|---|
| anthropic | 0.1198 |
| mistral | 0.0486 |
| **Totale** | **0.1684** |

Il simulatore non chiama modelli: costo zero.

## Confronti tra modelli e giri ripetuti

- [report-matching-1-2026-12-05.md](report-matching-1-2026-12-05.md)
- [report-ripetizioni-1-2026-12-05-haiku-high.md](report-ripetizioni-1-2026-12-05-haiku-high.md)
- [report-ripetizioni-1-2026-12-05-haiku-low.md](report-ripetizioni-1-2026-12-05-haiku-low.md)
- [report-ripetizioni-1-2026-12-05-haiku-xhigh.md](report-ripetizioni-1-2026-12-05-haiku-xhigh.md)
- [report-ripetizioni-1-2026-12-05-sonnet-low.md](report-ripetizioni-1-2026-12-05-sonnet-low.md)
- [report-ripetizioni-1-2026-12-05.md](report-ripetizioni-1-2026-12-05.md)
- [report-ripetizioni-1-2026-12-06-openrouter.md](report-ripetizioni-1-2026-12-06-openrouter.md)
