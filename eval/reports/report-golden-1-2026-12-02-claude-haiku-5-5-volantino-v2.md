# Report eval: scontrini e volantini

Golden set: versione 1, data 2026-12-01. Corse del 2026-12-02.
Scontrini annotati: 10. Pagine di volantino annotate: 7.

## Limiti del golden set

- Annotazioni precompilate da un modello e verificate a mano: un errore sistematico del modello può essere sfuggito alla verifica e favorirlo nel confronto.
- Nessuno scontrino Eurospin o Coop: le catene presenti sono Lidl, Conad e Iperlando.
- Solo 10 scontrini: le percentuali per campo hanno un'incertezza ampia e differenze di pochi punti non sono significative.
- Le offerte dei volantini sono valutate in questo report (7 pagine: Lidl 5, Eurospin 1, Coop 1; 50 offerte annotate). Le pagine sono poche e di tre catene: le percentuali per pagina hanno un'incertezza ampia.
- Nessuna offerta `multi_acquisto` nel golden set: il ramo del validatore che la esclude è coperto solo dai test con il `Provider` finto.
- Le annotazioni delle pagine sono state precompilate da un modello e verificate a mano: un errore sistematico può favorire il modello che l'ha prodotto. Le annotazioni riportano `validita_da`/`validita_a` dei volantini, che i prompt `volantino-v1` e `volantino-v2` vietano di dedurre dalla copertina.

## claude-haiku-5-5 (prompt scontrino-v2)

### Scontrini

Scontrini valutati: 10 su 10.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri: un valore conta se è identico all'annotazione. Le righe si allineano per sequenza sul testo normalizzato (maiuscole, spazi e punteggiatura non contano), ma `testo_grezzo` si confronta carattere per carattere: un refuso nel testo di una riga la fa contare come mancante più inventata.

| Metrica | Valore |
|---|---|
| Accuratezza `catena` | 100,0% |
| Accuratezza `data` | 90,0% |
| Accuratezza `ora` | 70,0% |
| Accuratezza `totale` | 100,0% |
| Accuratezza `testo_grezzo` | 94,9% |
| Accuratezza `quantita` | 94,9% |
| Accuratezza `prezzo` | 94,9% |
| Accuratezza `sconto` | 94,9% |
| Tasso di cifre errate | 9,4% |
| Costo totale (USD) | 0.0181445 |
| Costo medio per elemento (USD) | 0.001814 |
| Tempo medio per elemento (s) | 6.5 |

## claude-haiku-5-5 (prompt volantino-v2)

### Offerte dei volantini

Pagine valutate: 7 su 7.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri (ADR 0015). **Gate**: nella stessa pagina, un'offerta estratta è corretta se si accoppia uno a uno con un'annotata per `prezzo_confezione` identico al centesimo e nome normalizzato simile (soglia di somiglianza 0,6). **Severo**, solo informativo: un accoppiamento uno a uno massimo, calcolato a parte, sulle sole coppie del gate con tutti i campi uguali; confronta anche `testo_grezzo` carattere per carattere.

Gate di S1 (precision gate ≥ 70%): superato.

| Livello | Estratte | Annotate | Precision (gate) | Recall (gate) | Precision (severo) | Recall (severo) | Costo (USD) | Tempo (s) |
|---|---|---|---|---|---|---|---|---|
| Totale | 50 | 50 | 100,0% | 100,0% | 16,0% | 16,0% |  |  |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298 | 13 | 13 | 100,0% | 100,0% | 15,4% | 15,4% |  |  |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4 | 14 | 14 | 100,0% | 100,0% | 42,9% | 42,9% |  |  |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de | 23 | 23 | 100,0% | 100,0% | 0,0% | 0,0% |  |  |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298/page_002.webp | 13 | 13 | 100,0% | 100,0% | 15,4% | 15,4% | 0.002381 | 14.1 |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4/page_002.webp | 14 | 14 | 100,0% | 100,0% | 42,9% | 42,9% | 0.00366 | 23.4 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_002.webp | 4 | 4 | 100,0% | 100,0% | 0,0% | 0,0% | 0.0012065 | 7.1 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_003.webp | 8 | 8 | 100,0% | 100,0% | 0,0% | 0,0% | 0.001624 | 10.0 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_008.webp | 2 | 2 | 100,0% | 100,0% | 0,0% | 0,0% | 0.0007545 | 3.5 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_009.webp | 4 | 4 | 100,0% | 100,0% | 0,0% | 0,0% | 0.001041 | 6.0 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_010.webp | 5 | 5 | 100,0% | 100,0% | 0,0% | 0,0% | 0.001421 | 12.0 |

| Metrica | Valore |
|---|---|
| Costo totale (USD) | 0.0120880 |
| Costo medio per elemento (USD) | 0.001727 |
| Tempo medio per elemento (s) | 10.9 |

Offerte scartate: 0

## Esito del gate S1 (prompt volantino-v2)

Il gate si dichiara su `claude-haiku-5-5` (default) col prompt `volantino-v2` (ticket 06, ADR 0019): **superato** (precision gate 100,0% su una soglia di 70%). Una corsa per provider, nessuna ripetizione per migliorare i numeri. I numeri v1 (report `report-golden-1-2026-12-02-<modello>-volantino-v1.md`) restano nel repo: il gate v1 non era superato (26,0%) per una differenza di regole su `testo_grezzo`, non per i prezzi.

La regola di `testo_grezzo` di v2 è stata ricavata dalle annotazioni dopo aver visto le predizioni v1 e le annotazioni sono precompilate da un modello: il numero v2 può favorire il modello e va letto con questo limite (ADR 0019). Con 7 pagine e 50 offerte l'incertezza resta ampia.

| Modello | Prompt | Estratte / annotate | Precision gate | Recall gate | Precision severo | Recall severo | Scartate | Costo (USD) |
|---|---|---|---|---|---|---|---|---|
| claude-haiku-5-5 | volantino-v1 | 50 / 50 | 26,0% | 26,0% | 0,0% | 0,0% | 0 | 0,0118 |
| claude-haiku-5-5 | volantino-v2 | 50 / 50 | 100,0% | 100,0% | 16,0% | 16,0% | 0 | 0,0121 |

Severo basso: a parità di prezzo la maggior parte delle differenze è su `validita_da`/`validita_a` (annotate, ma i prompt vietano di dedurle dalla copertina), `marca`, `prezzo_unitario` e confezione; `testo_grezzo` identico all'annotazione in 40 offerte su 50 (Haiku) e 33 su 50 (Mistral). Non si corregge in questo ticket.
