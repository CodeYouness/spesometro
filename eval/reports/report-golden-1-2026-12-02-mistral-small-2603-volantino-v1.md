# Report eval: scontrini e volantini

Golden set: versione 1, data 2026-12-01. Corse del 2026-12-02.
Scontrini annotati: 10. Pagine di volantino annotate: 7.

## Limiti del golden set

- Annotazioni precompilate da un modello e verificate a mano: un errore sistematico del modello può essere sfuggito alla verifica e favorirlo nel confronto.
- Nessuno scontrino Eurospin o Coop: le catene presenti sono Lidl, Conad e Iperlando.
- Solo 10 scontrini: le percentuali per campo hanno un'incertezza ampia e differenze di pochi punti non sono significative.
- Le offerte dei volantini sono valutate in questo report (7 pagine: Lidl 5, Eurospin 1, Coop 1; 50 offerte annotate). Le pagine sono poche e di tre catene: le percentuali per pagina hanno un'incertezza ampia.
- Nessuna offerta `multi_acquisto` nel golden set: il ramo del validatore che la esclude è coperto solo dai test con il `Provider` finto.
- Le annotazioni delle pagine sono state precompilate da un modello e verificate a mano: un errore sistematico può favorire il modello che l'ha prodotto. Le annotazioni riportano `validita_da`/`validita_a` dei volantini, che il prompt `volantino-v1` vieta di dedurre dalla copertina.

## mistral-small-2603 (prompt scontrino-v2)

### Scontrini

Scontrini valutati: 9 su 10.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri: un valore conta se è identico all'annotazione. Le righe si allineano per sequenza sul testo normalizzato (maiuscole, spazi e punteggiatura non contano), ma `testo_grezzo` si confronta carattere per carattere: un refuso nel testo di una riga la fa contare come mancante più inventata.

| Metrica | Valore |
|---|---|
| Accuratezza `catena` | 90,0% |
| Accuratezza `data` | 10,0% |
| Accuratezza `ora` | 0,0% |
| Accuratezza `totale` | 90,0% |
| Accuratezza `testo_grezzo` | 65,4% |
| Accuratezza `quantita` | 61,5% |
| Accuratezza `prezzo` | 65,4% |
| Accuratezza `sconto` | 60,3% |
| Tasso di cifre errate | 47,1% |
| Costo totale (USD) | 0.02516490 |
| Costo medio per elemento (USD) | 0.002796 |
| Tempo medio per elemento (s) | 7.2 |

## mistral-small-2603 (prompt volantino-v1)

### Offerte dei volantini

Pagine valutate: 7 su 7.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri (ADR 0015). **Gate**: nella stessa pagina, un'offerta estratta è corretta se si accoppia uno a uno con un'annotata per `prezzo_confezione` identico al centesimo e nome normalizzato simile (soglia di somiglianza 0,6). **Severo**, solo informativo: un accoppiamento uno a uno massimo, calcolato a parte, sulle sole coppie del gate con tutti i campi uguali; confronta anche `testo_grezzo` carattere per carattere.

Gate di S1 (precision gate ≥ 70%): non superato.

| Livello | Estratte | Annotate | Precision (gate) | Recall (gate) | Precision (severo) | Recall (severo) |
|---|---|---|---|---|---|---|
| Totale | 35 | 50 | 45,7% | 32,0% | 0,0% | 0,0% |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298 | 13 | 13 | 76,9% | 76,9% | 0,0% | 0,0% |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4 | 1 | 14 | 100,0% | 7,1% | 0,0% | 0,0% |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de | 21 | 23 | 23,8% | 21,7% | 0,0% | 0,0% |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298/page_002.webp | 13 | 13 | 76,9% | 76,9% | 0,0% | 0,0% |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4/page_002.webp | 1 | 14 | 100,0% | 7,1% | 0,0% | 0,0% |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_002.webp | 4 | 4 | 50,0% | 50,0% | 0,0% | 0,0% |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_003.webp | 8 | 8 | 12,5% | 12,5% | 0,0% | 0,0% |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_008.webp | 0 | 2 | n/d | 0,0% | n/d | 0,0% |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_009.webp | 4 | 4 | 25,0% | 25,0% | 0,0% | 0,0% |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_010.webp | 5 | 5 | 20,0% | 20,0% | 0,0% | 0,0% |

| Metrica | Valore |
|---|---|
| Costo totale (USD) | 0.00766695 |
| Costo medio per elemento (USD) | 0.001095 |
| Tempo medio per elemento (s) | 9.4 |

Offerte scartate: 15 (prezzi_incoerenti: 15)

## Esito del gate S1

Il gate si dichiara su `claude-haiku-5-5` (default): **non superato**. Numeri delle corse del 2026-12-02 col prompt `volantino-v1` corretto (commit 331efd3), una corsa per provider, nessuna ripetizione per migliorare i numeri; l'esito si registra e basta, senza inserimento assistito in S1.

| Modello | Estratte / annotate | Precision gate | Recall gate | Precision severo | Recall severo | Scartate | Costo (USD) | Costo per pagina | Tempo per pagina |
|---|---|---|---|---|---|---|---|---|---|
| claude-haiku-5-5 | 50 / 50 | 26,0% | 26,0% | 0,0% | 0,0% | 0 | 0,0118 | 0,0017 | 10,2 s |
| mistral-small-2603 | 35 / 50 | 45,7% | 32,0% | 0,0% | 0,0% | 15 `prezzi_incoerenti` | 0,0077 | 0,0011 | 9,4 s |

## Offerte scartate

- Haiku: 0.
- Mistral: 15, tutte `prezzi_incoerenti` (Eurospin 13, Lidl p.008 2), nessuna `non_valida`. Sono tante, ma la tolleranza del validatore non si tocca: un cambio richiede una nuova ADR (0018). Su Eurospin il prezzo unitario stampato è per 100 g o per 10 g mentre la confezione letta da Mistral è in grammi: va verificato se lo scarto è corretto o se il validatore è troppo severo sulle unità di Mistral.

## Perché la precision è bassa

I prezzi estratti coincidono con quelli annotati (esempio Lidl p.010: 1,99, 1,79, 2,79, 1,11, 1,49 tutti presenti), ma il gate accoppia anche per somiglianza del nome (soglia 0,6) e il nome è il `testo_grezzo`: il modello trascrive tutto il testo dell'offerta («Banane Bio Al kg -28% 2.79 1.99»), l'annotazione solo il prodotto («Banane Bio»). Il gate misura quindi in gran parte la somiglianza fra due stili di `testo_grezzo`, non la correttezza dei prezzi. Per lo stesso motivo (e per le date di validità `null` nelle predizioni) il severo è 0% per entrambi. Il numero va letto con questo limite; correggere annotazioni o criterio di accoppiamento è fuori da questo ticket.
