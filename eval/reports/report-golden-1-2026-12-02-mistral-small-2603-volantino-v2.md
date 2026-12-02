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

## mistral-small-2603 (prompt volantino-v2)

### Offerte dei volantini

Pagine valutate: 7 su 7.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri (ADR 0015). **Gate**: nella stessa pagina, un'offerta estratta è corretta se si accoppia uno a uno con un'annotata per `prezzo_confezione` identico al centesimo e nome normalizzato simile (soglia di somiglianza 0,6). **Severo**, solo informativo: un accoppiamento uno a uno massimo, calcolato a parte, sulle sole coppie del gate con tutti i campi uguali; confronta anche `testo_grezzo` carattere per carattere.

Soglia di precision gate (≥ 70%): raggiunta. Non è un gate: il gate di S1 si dichiara su `claude-haiku-5-5`.

| Livello | Estratte | Annotate | Precision (gate) | Recall (gate) | Precision (severo) | Recall (severo) | Costo (USD) | Tempo (s) |
|---|---|---|---|---|---|---|---|---|
| Totale | 49 | 50 | 91,8% | 90,0% | 0,0% | 0,0% |  |  |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298 | 12 | 13 | 75,0% | 69,2% | 0,0% | 0,0% |  |  |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4 | 14 | 14 | 100,0% | 100,0% | 0,0% | 0,0% |  |  |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de | 23 | 23 | 95,7% | 95,7% | 0,0% | 0,0% |  |  |
| raw/volantini/coop/2026-09-11_2027-01-03_coop-3791298/page_002.webp | 12 | 13 | 75,0% | 69,2% | 0,0% | 0,0% | 0.00098025 | 5.4 |
| raw/volantini/eurospin/2026-10-22_2026-11-01_fd83389800d4/page_002.webp | 14 | 14 | 100,0% | 100,0% | 0,0% | 0,0% | 0.0017061 | 10.3 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_002.webp | 4 | 4 | 100,0% | 100,0% | 0,0% | 0,0% | 0.00072675 | 3.7 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_003.webp | 8 | 8 | 87,5% | 87,5% | 0,0% | 0,0% | 0.00113355 | 6.6 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_008.webp | 2 | 2 | 100,0% | 100,0% | 0,0% | 0,0% | 0.00053895 | 2.3 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_009.webp | 4 | 4 | 100,0% | 100,0% | 0,0% | 0,0% | 0.00070515 | 3.4 |
| raw/volantini/lidl/2026-11-02_2026-11-11_7b393fa180de/page_010.webp | 5 | 5 | 100,0% | 100,0% | 0,0% | 0,0% | 0.00083655 | 4.8 |

| Metrica | Valore |
|---|---|
| Costo totale (USD) | 0.00662730 |
| Costo medio per elemento (USD) | 0.000947 |
| Tempo medio per elemento (s) | 5.2 |

Offerte scartate: 0

## Esito del gate S1 (prompt volantino-v2)

Il gate si dichiara su `claude-haiku-5-5` (default) col prompt `volantino-v2` (ticket 06, ADR 0019): **superato** (precision gate 100,0% su una soglia di 70%). Una corsa per provider, nessuna ripetizione per migliorare i numeri. I numeri v1 (report `report-golden-1-2026-12-02-<modello>-volantino-v1.md`) restano nel repo: il gate v1 non era superato (26,0%) per una differenza di regole su `testo_grezzo`, non per i prezzi.

La regola di `testo_grezzo` di v2 è stata ricavata dalle annotazioni dopo aver visto le predizioni v1 e le annotazioni sono precompilate da un modello: il numero v2 può favorire il modello e va letto con questo limite (ADR 0019). Con 7 pagine e 50 offerte l'incertezza resta ampia.

| Modello | Prompt | Estratte / annotate | Precision gate | Recall gate | Precision severo | Recall severo | Scartate | Costo (USD) |
|---|---|---|---|---|---|---|---|---|
| mistral-small-2603 | volantino-v1 | 35 / 50 | 45,7% | 32,0% | 0,0% | 0,0% | 15 `prezzi_incoerenti` | 0,0077 |
| mistral-small-2603 | volantino-v2 | 49 / 50 | 91,8% | 90,0% | 0,0% | 0,0% | 0 | 0,0066 |

Severo basso: a parità di prezzo la maggior parte delle differenze è su `validita_da`/`validita_a` (annotate, ma i prompt vietano di dedurle dalla copertina), `marca`, `prezzo_unitario` e confezione; `testo_grezzo` identico all'annotazione in 40 offerte su 50 (Haiku) e 33 su 50 (Mistral). Non si corregge in questo ticket.
